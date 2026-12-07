"""Unit & integration tests cho API Connector & Integration Flow Services (Task 121 Bước 3)."""

from __future__ import annotations

import base64
import io
import json
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from email.message import Message
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, create_engine, select

from app.core.context import Ctx, Role
from app.core.crypto import decrypt_secret
from app.db.helpers import pk_from_insert
from app.db.metadata import (
    metadata,
    recon_api_connector,
    recon_audit_log,
    recon_batch_def,
    recon_batch_def_item,
    recon_batch_run,
    recon_data_source,
    recon_ingest_batch,
    recon_integration_flow,
    recon_run,
    recon_run_queue,
    recon_template,
    recon_template_version,
    recon_user,
)
from app.engine.catalog import invalidate_catalog_cache
from app.schemas.errors import ErrorCode
from app.services.api_connector import (
    _compute_effective_cache_ttl,
    _extract_token_ttl_seconds,
    clear_connector_token_cache,
    create_api_connector,
    fetch_connector_records,
    get_api_connector,
    inspect_api_connector_json,
    list_api_connectors,
    test_api_connector,
    update_api_connector,
)
from app.services.dataset import create_dataset, query_dataset_sample
from app.services.integration_flow import (
    claim_and_run_due_flows,
    create_integration_flow,
    discover_and_prepare_rest_flow,
    dry_run_integration_flow,
    execute_flow_with_records,
    fetch_flow_raw_json_preview,
    get_flow_execution_detail,
    get_flow_run_progress,
    get_integration_flow,
    kill_all_orphaned_flow_jobs,
    kill_flow_job,
    list_flow_executions,
    list_integration_flows,
    list_running_flow_jobs,
    run_integration_flow_now,
    start_integration_flow_async,
    update_integration_flow,
)


class _MockHttpHandler(urllib.request.BaseHandler):
    """In-memory urllib handler để kiểm thử xác thực, phân trang và payload mà không mở mạng thật."""

    handler_order = 100

    def __init__(
        self,
        responder: Callable[[urllib.request.Request], tuple[int, dict[str, Any] | str]],
    ) -> None:
        self._responder = responder
        self.requests: list[urllib.request.Request] = []

    def http_open(self, req: urllib.request.Request) -> urllib.response.addinfourl:
        return self._handle(req)

    def https_open(self, req: urllib.request.Request) -> urllib.response.addinfourl:
        return self._handle(req)

    def _handle(self, req: urllib.request.Request) -> urllib.response.addinfourl:
        self.requests.append(req)
        status, body_obj = self._responder(req)
        raw_bytes = body_obj.encode("utf-8") if isinstance(body_obj, str) else json.dumps(body_obj).encode("utf-8")
        headers = Message()
        headers["Content-Type"] = "application/json; charset=utf-8"
        if status >= 400:
            raise urllib.error.HTTPError(
                req.full_url,
                status,
                f"HTTP {status}",
                headers,
                io.BytesIO(raw_bytes),
            )
        resp = urllib.response.addinfourl(
            io.BytesIO(raw_bytes),
            headers,
            req.full_url,
            status,
        )
        resp.msg = "OK"  # type: ignore[attr-defined]
        return resp


def _make_mock_opener(
    responder: Callable[[urllib.request.Request], tuple[int, dict[str, Any] | str]],
) -> tuple[urllib.request.OpenerDirector, _MockHttpHandler]:
    handler = _MockHttpHandler(responder)
    opener = urllib.request.build_opener(handler)
    return opener, handler


def _sales_hub_dataset_payload() -> dict[str, Any]:
    return {
        "code": "SALES_HUB",
        "name": "Kho doanh thu tích hợp",
        "default_write_mode": "APPEND",
        "business_keys": ["TXN_ID"],
        "partition_col": "SALE_DATE",
        "columns": [
            {
                "col_name": "TXN_ID",
                "label": "Mã giao dịch",
                "data_type": "STRING",
                "max_length": 60,
                "is_required": True,
                "is_business_key": True,
            },
            {
                "col_name": "SALE_DATE",
                "label": "Ngày bán",
                "data_type": "DATE",
                "is_required": True,
            },
            {
                "col_name": "AMOUNT",
                "label": "Doanh tiền",
                "data_type": "NUMBER",
                "precision": 28,
                "scale": 2,
                "is_required": True,
            },
            {
                "col_name": "CHANNEL",
                "label": "Kênh",
                "data_type": "STRING",
                "max_length": 30,
                "is_required": False,
                "norm_rules": ["trim", "upper"],
            },
        ],
    }


def _seed_template_and_batch_for_post_actions(engine: Engine, now: datetime) -> tuple[int, int]:
    """Tạo Data Source mẫu, Template ACTIVE và Batch Def để kiểm thử TRIGGER_TEMPLATE_RUN / TRIGGER_BATCH_RUN."""
    sample_config = {
        "schema_version": 1,
        "file": {"sheet": "Sheet1", "header_row": 1, "data_start_row": 2},
        "fields": [
            {"name": "TXN_ID", "label": "Mã GD", "excel": "TXN_ID", "db": "TXN_ID", "type": "text", "required": True},
            {
                "name": "SALE_DATE",
                "label": "Ngày",
                "excel": "SALE_DATE",
                "db": "SALE_DATE",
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
        "db_source": {
            "kind": "table",
            "table": "SRC_SALES",
            "filters": [
                {"param": "p_from", "column": "SALE_DATE", "op": ">="},
                {"param": "p_to", "column": "SALE_DATE", "op": "<="},
            ],
            "params": [
                {"name": "p_from", "type": "datetime", "source": "user", "label": "Từ ngày", "required": True},
                {"name": "p_to", "type": "datetime", "source": "user", "label": "Đến ngày", "required": True},
            ],
        },
        "time_filter": {
            "excel_field": "SALE_DATE",
            "db_column": "SALE_DATE",
            "granularity": "date",
            "max_range_days": 93,
        },
        "profiles": [
            {
                "code": "DEFAULT",
                "name": "Đối soát doanh thu",
                "is_default": True,
                "aggregate": True,
                "group_by": ["TXN_ID"],
                "main_measure": "SUM_AMT",
                "measures": [
                    {
                        "name": "SUM_AMT",
                        "label": "Tổng tiền",
                        "field": "AMOUNT",
                        "agg": "sum",
                        "compare": "abs_tol",
                        "tolerance": 0,
                    }
                ],
            }
        ],
    }
    with engine.begin() as conn:
        ds_res = conn.execute(
            recon_data_source.insert().values(
                NAME="ORACLE_DEV_MOCK",
                ENV="DEV",
                PURPOSE="RECON",
                DB_TYPE="SQLITE",
                FILE_PATH=":memory:",
                CALL_TIMEOUT_S=60,
                MAX_ROWS=100_000,
                IS_ACTIVE="Y",
                IS_CURRENT_METADATA="N",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        ds_id = pk_from_insert(ds_res)

        t_res = conn.execute(
            recon_template.insert().values(
                CODE="TPL_SALES_HUB",
                NAME="Đối soát Sales Hub",
                OWNER="admin",
                STATUS="ACTIVE",
                CURRENT_VERSION=1,
                CREATED_AT=now,
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )
        tpl_id = pk_from_insert(t_res)

        conn.execute(
            recon_template_version.insert().values(
                TEMPLATE_ID=tpl_id,
                VERSION=1,
                STATUS="ACTIVE",
                DATA_SOURCE_ID=ds_id,
                CONFIG_JSON=sample_config,
                CREATED_BY="admin",
                CREATED_AT=now,
                ACTIVATED_AT=now,
            )
        )

        b_res = conn.execute(
            recon_batch_def.insert().values(
                CODE="BATCH_SALES_EOD",
                NAME="Bộ đối soát cuối ngày",
                STATUS="ACTIVE",
                MAX_PARALLEL_PER_DS=2,
                OWNER_ID=1,
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_BY="admin",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )
        batch_def_id = pk_from_insert(b_res)

        conn.execute(
            recon_batch_def_item.insert().values(
                BATCH_DEF_ID=batch_def_id,
                TEMPLATE_ID=tpl_id,
                SEQ_NO=1,
                PRIORITY=10,
                PROFILE_CODE="DEFAULT",
                DATA_SOURCE_ID=ds_id,
                FILE_PATTERN="*.xlsx",
                MULTI_FILE="N",
                IS_REQUIRED="Y",
                IS_ACTIVE="Y",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_BY="admin",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )

    return tpl_id, batch_def_id


@pytest.fixture
def int_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Engine, dict[str, Ctx]]:
    invalidate_catalog_cache()
    clear_connector_token_cache()
    db_file = tmp_path / "integration_svc_test.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("RECON_SECRET_KEY", "unit-test-fernet-key-987654321")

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
        "app.services.dataset",
        "app.services.api_connector",
        "app.services.integration_flow",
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


# ==============================================================================
# 1. API Connector CRUD, RBAC, Fernet Encryption, SSRF & Auth/Pagination Fetch
# ==============================================================================


def test_api_connector_crud_fernet_encryption_and_rbac(
    int_env: tuple[Engine, dict[str, Ctx]],
) -> None:
    engine, ctxs = int_env
    raw_secret_token = "tok_test_super_sensitive_999"

    # OPERATOR and VIEWER denied access to integrations menu
    for denied_role in ("operator", "viewer"):
        res_denied = list_api_connectors(ctxs[denied_role])
        assert not res_denied.ok
        assert res_denied.code == ErrorCode.FORBIDDEN

    # TEMPLATE_OWNER can create standard public connector, secret encrypted via Fernet
    res_create = create_api_connector(
        ctxs["owner"],
        {
            "code": "PARTNER_CRM",
            "name": "Partner CRM API",
            "base_url": "https://93.184.216.34/api",
            "auth_type": "BEARER",
            "auth_config": {"token": raw_secret_token},
            "default_headers": {"Accept": "application/json"},
            "timeout_sec": 25,
        },
    )
    assert res_create.ok, res_create.message
    assert res_create.data is not None
    conn_id = int(res_create.data["id"])
    assert res_create.data["has_auth_secret"] is True
    assert raw_secret_token not in json.dumps(res_create.data)

    # Verify DB stores Fernet ciphertext (never plaintext) and RECON_AUDIT_LOG has zero secret leak
    with engine.connect() as conn:
        db_row = conn.execute(select(recon_api_connector).where(recon_api_connector.c.ID == conn_id)).mappings().one()
        enc_val = str(db_row["AUTH_CONFIG_ENC"])
        assert raw_secret_token not in enc_val
        decrypted_cfg = json.loads(decrypt_secret(enc_val))
        assert decrypted_cfg["token"] == raw_secret_token

        audit_rows = conn.execute(select(recon_audit_log)).mappings().all()
        assert len(audit_rows) >= 1
        assert raw_secret_token not in json.dumps([dict(r) for r in audit_rows], default=str)
        assert enc_val not in json.dumps([dict(r) for r in audit_rows], default=str)

    # List & Get never expose secret
    res_list = list_api_connectors(ctxs["owner"])
    assert res_list.ok and res_list.data is not None
    assert len(res_list.data) == 1
    assert raw_secret_token not in json.dumps(res_list.data)

    res_get = get_api_connector(ctxs["owner"], conn_id)
    assert res_get.ok and res_get.data is not None
    assert res_get.data["has_auth_secret"] is True
    assert "auth_config" not in res_get.data
    assert "auth_config_enc" not in res_get.data

    # Duplicate CODE rejected
    dup = create_api_connector(
        ctxs["owner"],
        {"code": "PARTNER_CRM", "name": "Dup", "base_url": "https://93.184.216.34"},
    )
    assert not dup.ok
    assert dup.code == ErrorCode.API_CONNECTOR_CODE_EXISTS

    # TEMPLATE_OWNER forbidden from enabling allow_private_net=True on create OR update
    forbid_create = create_api_connector(
        ctxs["owner"],
        {
            "code": "LAN_ERP",
            "name": "Internal ERP",
            "base_url": "http://10.10.1.5:8080/api",
            "allow_private_net": True,
        },
    )
    assert not forbid_create.ok
    assert forbid_create.code == ErrorCode.FORBIDDEN

    forbid_upd = update_api_connector(
        ctxs["owner"],
        conn_id,
        {"allow_private_net": True, "row_version": 1},
    )
    assert not forbid_upd.ok
    assert forbid_upd.code == ErrorCode.FORBIDDEN

    # ADMIN CAN create/update allow_private_net=True, and TEMPLATE_OWNER cannot hijack its base_url
    lan_res = create_api_connector(
        ctxs["admin"],
        {
            "code": "LAN_ERP",
            "name": "Internal ERP",
            "base_url": "http://10.10.1.5:8080/api",
            "allow_private_net": True,
        },
    )
    assert lan_res.ok and lan_res.data is not None
    lan_id = int(lan_res.data["id"])
    assert lan_res.data["allow_private_net"] is True

    hijack = update_api_connector(
        ctxs["owner"],
        lan_id,
        {"base_url": "http://10.10.99.99:8080/admin"},
    )
    assert not hijack.ok
    assert hijack.code == ErrorCode.FORBIDDEN

    # TEMPLATE_OWNER also cannot inject internal OAuth2 token_url or disable SSL on ALLOW_PRIVATE_NET='Y' connector
    hijack_token_url = update_api_connector(
        ctxs["owner"],
        lan_id,
        {
            "auth_type": "OAUTH2_CLIENT_CREDENTIALS",
            "auth_config": {
                "token_url": "http://10.10.99.99:8080/oauth/token",
                "client_id": "x",
                "client_secret": "sec_placeholder",
            },
        },
    )
    assert not hijack_token_url.ok
    assert hijack_token_url.code == ErrorCode.FORBIDDEN

    hijack_ssl = update_api_connector(ctxs["owner"], lan_id, {"verify_ssl": False})
    assert not hijack_ssl.ok
    assert hijack_ssl.code == ErrorCode.FORBIDDEN

    # Partial update preserves existing encrypted secret and increments ROW_VERSION; stale version fails
    upd_ok = update_api_connector(ctxs["owner"], conn_id, {"timeout_sec": 60, "row_version": 1})
    assert upd_ok.ok and upd_ok.data is not None
    assert upd_ok.data["timeout_sec"] == 60
    assert upd_ok.data["has_auth_secret"] is True
    assert upd_ok.data["row_version"] == 2

    upd_stale = update_api_connector(ctxs["owner"], conn_id, {"timeout_sec": 90, "row_version": 1})
    assert not upd_stale.ok
    assert upd_stale.code == ErrorCode.STALE_DATA


def test_api_connector_ssrf_blocking_auth_modes_and_pagination(
    int_env: tuple[Engine, dict[str, Ctx]],
) -> None:
    engine, ctxs = int_env

    # 1. SSRF blocks 127.0.0.1 when allow_private_net=False and 169.254.169.254 ALWAYS
    res_loop = create_api_connector(
        ctxs["owner"],
        {"code": "BAD_LOOPBACK", "name": "Loop", "base_url": "http://127.0.0.1:8050"},
    )
    assert res_loop.ok and res_loop.data is not None
    ping_loop = test_api_connector(ctxs["owner"], int(res_loop.data["id"]))
    assert not ping_loop.ok
    assert ping_loop.code == ErrorCode.SSRF_BLOCKED

    res_meta = create_api_connector(
        ctxs["admin"],
        {
            "code": "BAD_IMDS",
            "name": "Metadata",
            "base_url": "http://169.254.169.254",
            "allow_private_net": True,
        },
    )
    assert res_meta.ok and res_meta.data is not None
    ping_meta = test_api_connector(
        ctxs["admin"],
        int(res_meta.data["id"]),
        endpoint_path="/latest/meta-data",
        allow_loopback_for_test=True,
    )
    assert not ping_meta.ok
    assert ping_meta.code == ErrorCode.SSRF_BLOCKED

    # 2. API_KEY + BASIC + OAUTH2_CLIENT_CREDENTIALS + PAGE/OFFSET/CURSOR pagination
    token_calls = 0

    def oauth_and_api_responder(req: urllib.request.Request) -> tuple[int, dict[str, Any]]:
        nonlocal token_calls
        parsed = urllib.parse.urlsplit(req.full_url)
        qs = dict(urllib.parse.parse_qsl(parsed.query))

        if parsed.path == "/oauth/token":
            token_calls += 1
            raw_post = req.data if isinstance(req.data, bytes) else b""
            body_qs = dict(urllib.parse.parse_qsl(raw_post.decode("utf-8")))
            assert body_qs["grant_type"] == "client_credentials"
            expected_oauth_b64 = base64.b64encode(b"cid_1:csec_test_1").decode("ascii")
            oauth_hdr = req.get_header("Authorization") or req.headers.get("Authorization")
            assert oauth_hdr == f"Basic {expected_oauth_b64}"
            return 200, {"access_token": "oauth_issued_tok_777", "expires_in": 3600}

        auth_hdr = req.get_header("Authorization") or req.headers.get("Authorization")
        if parsed.path == "/v1/paged":
            assert auth_hdr == "Bearer oauth_issued_tok_777"
            page = int(qs.get("page", "1"))
            if page == 1:
                return 200, {"data": [{"id": "T1"}, {"id": "T2"}]}
            if page == 2:
                return 200, {"data": [{"id": "T3"}]}
            return 200, {"data": []}

        if parsed.path == "/v1/basic-offset":
            expected_b64 = base64.b64encode(b"svc_u:pw_test_1").decode("ascii")
            assert auth_hdr == f"Basic {expected_b64}"
            off = int(qs.get("offset", "0"))
            all_items = [{"id": "O1"}, {"id": "O2"}, {"id": "O3"}]
            return 200, {"rows": all_items[off : off + 2]}

        if parsed.path == "/v1/apikey-cursor":
            hdr_map = {k.lower(): v for k, v in req.header_items()}
            assert hdr_map.get("x-partner-key") == "key_test_abc123"
            cur = qs.get("cursor")
            if cur is None:
                return 200, {"items": [{"id": "C1"}], "next": "cur_2"}
            return 200, {"items": [{"id": "C2"}], "next": None}

        return 404, {"error": "not found"}

    opener, _ = _make_mock_opener(oauth_and_api_responder)

    # Test OAuth2 + PAGE mode (token fetched ONCE across 2 pages!)
    c_oauth = create_api_connector(
        ctxs["admin"],
        {
            "code": "OAUTH_PARTNER",
            "name": "OAuth Partner",
            "base_url": "https://93.184.216.34",
            "auth_type": "OAUTH2_CLIENT_CREDENTIALS",
            "auth_config": {
                "token_url": "https://93.184.216.34/oauth/token",
                "client_id": "cid_1",
                "client_secret": "csec_test_1",
            },
        },
    )
    assert c_oauth.ok and c_oauth.data is not None
    page_res = fetch_connector_records(
        int(c_oauth.data["id"]),
        {
            "endpoint_path": "/v1/paged",
            "records_json_path": "$.data",
            "pagination_mode": "PAGE",
            "page_size": 2,
            "max_pages": 5,
            "max_rows": 100,
        },
        opener=opener,
        engine=engine,
    )
    assert [r["id"] for r in page_res.records] == ["T1", "T2", "T3"]
    assert page_res.pages_fetched == 2
    assert token_calls == 1

    # Test BASIC + OFFSET mode + test_api_connector
    c_basic = create_api_connector(
        ctxs["owner"],
        {
            "code": "BASIC_PARTNER",
            "name": "Basic Partner",
            "base_url": "https://93.184.216.34",
            "auth_type": "BASIC",
            "auth_config": {"username": "svc_u", "password": "pw_test_1"},
        },
    )
    assert c_basic.ok and c_basic.data is not None
    ping_basic = test_api_connector(
        ctxs["owner"],
        int(c_basic.data["id"]),
        endpoint_path="/v1/basic-offset",
        opener=opener,
    )
    assert ping_basic.ok and ping_basic.data is not None
    assert ping_basic.data["status_code"] == 200

    off_res = fetch_connector_records(
        int(c_basic.data["id"]),
        {
            "endpoint_path": "/v1/basic-offset",
            "records_json_path": "$.rows",
            "pagination_mode": "OFFSET",
            "page_size": 2,
        },
        opener=opener,
        engine=engine,
    )
    assert [r["id"] for r in off_res.records] == ["O1", "O2", "O3"]

    # Test API_KEY + CURSOR mode
    c_apikey = create_api_connector(
        ctxs["owner"],
        {
            "code": "APIKEY_PARTNER",
            "name": "ApiKey Partner",
            "base_url": "https://93.184.216.34",
            "auth_type": "API_KEY",
            "auth_config": {"header_name": "X-Partner-Key", "api_key": "key_test_abc123"},
        },
    )
    assert c_apikey.ok and c_apikey.data is not None
    cur_res = fetch_connector_records(
        int(c_apikey.data["id"]),
        {
            "endpoint_path": "/v1/apikey-cursor",
            "records_json_path": "$.items",
            "pagination_mode": "CURSOR",
            "next_cursor_json_path": "$.next",
        },
        opener=opener,
        engine=engine,
    )
    assert [r["id"] for r in cur_res.records] == ["C1", "C2"]


# ==============================================================================
# 2. Integration Flow: Per-Source WRITE_MODE, Dry-run, Post-Actions & Scheduler
# ==============================================================================


def test_two_flows_same_dataset_with_independent_write_modes_and_dry_run(
    int_env: tuple[Engine, dict[str, Ctx]],
) -> None:
    engine, ctxs = int_env

    # 1. Create shared Dataset SALES_HUB (default_write_mode=APPEND, BK=[TXN_ID], part=SALE_DATE)
    ds_res = create_dataset(ctxs["owner"], _sales_hub_dataset_payload())
    assert ds_res.ok and ds_res.data is not None
    ds_id = int(ds_res.data["id"])

    conn_res = create_api_connector(
        ctxs["owner"],
        {"code": "POS_API", "name": "POS API", "base_url": "https://93.184.216.34"},
    )
    assert conn_res.ok and conn_res.data is not None
    conn_id = int(conn_res.data["id"])

    field_mapping = [
        {"source": "tx.id", "target": "TXN_ID"},
        {"source": "tx.date", "target": "SALE_DATE"},
        {"source": "amount", "target": "AMOUNT"},
        {"source": "channel", "target": "CHANNEL"},
    ]

    # 2. Create Flow A -> WRITE_MODE = 'UPSERT' (intraday)
    flow_a_res = create_integration_flow(
        ctxs["owner"],
        {
            "code": "FLOW_POS_INTRADAY_UPSERT",
            "name": "Luồng POS trong ngày (UPSERT)",
            "source_type": "REST_API",
            "api_connector_id": conn_id,
            "source_config": {"endpoint_path": "/v1/intraday", "records_json_path": "$.items"},
            "target_dataset_id": ds_id,
            "write_mode": "UPSERT",
            "dedup_policy": "LAST_WINS",
            "field_mapping": field_mapping,
            "schedule_enabled": True,
            "cron_expr": "*/30 8-20 * * *",
        },
        now_utc=datetime(2026, 12, 5, 2, 0, 0),
    )
    assert flow_a_res.ok and flow_a_res.data is not None
    flow_a_id = int(flow_a_res.data["id"])
    assert flow_a_res.data["write_mode"] == "UPSERT"
    assert flow_a_res.data["next_run_at"] == "2026-12-05T02:30:00"

    # 3. Create Flow B -> WRITE_MODE = 'REPLACE_RANGE' (EOD settlement) targeting SAME Dataset!
    flow_b_res = create_integration_flow(
        ctxs["owner"],
        {
            "code": "FLOW_POS_EOD_REPLACE",
            "name": "Luồng chốt cuối ngày (REPLACE_RANGE)",
            "source_type": "REST_API",
            "api_connector_id": conn_id,
            "source_config": {"endpoint_path": "/v1/eod", "records_json_path": "$.items"},
            "target_dataset_id": ds_id,
            "write_mode": "REPLACE_RANGE",
            "range_mode": "PAYLOAD_MIN_MAX",
            "field_mapping": field_mapping,
            "schedule_enabled": False,
        },
    )
    assert flow_b_res.ok and flow_b_res.data is not None
    flow_b_id = int(flow_b_res.data["id"])
    assert flow_b_res.data["write_mode"] == "REPLACE_RANGE"
    assert flow_b_res.data["next_run_at"] is None

    # 4. Dry-run Flow A (preview <= 20 rows + reports row errors, writes ZERO rows to RECON_DS_SALES_HUB)
    dry_opener, _ = _make_mock_opener(
        lambda req: (
            200,
            {
                "items": [
                    {
                        "tx": {"id": f"DRY-{i:02d}", "date": "2026-12-01"},
                        "amount": "100.50",
                        "channel": " web ",
                    }
                    for i in range(25)
                ]
                + [
                    {
                        "tx": {"id": "DRY-BAD", "date": "not-a-date"},
                        "amount": "abc",
                        "channel": "pos",
                    }
                ]
            },
        )
    )
    dry_res = dry_run_integration_flow(ctxs["owner"], flow_a_id, opener=dry_opener)
    assert dry_res.ok and dry_res.data is not None
    assert dry_res.data["total_rows"] == 26
    assert dry_res.data["valid_rows"] == 25
    assert dry_res.data["rejected_rows"] == 1
    assert len(dry_res.data["preview_rows"]) == 20
    assert dry_res.data["preview_rows"][0]["CHANNEL"] == "WEB"
    assert len(dry_res.data["errors"]) >= 1

    # Confirm zero physical rows or ingest batches written during dry-run
    sample_after_dry = query_dataset_sample(ctxs["owner"], ds_id)
    assert sample_after_dry.ok and sample_after_dry.data is not None
    assert sample_after_dry.data["total_rows"] == 0

    # 5. Execute Flow A (UPSERT): first run inserts TX1 (Dec 01), TX2 (Dec 02), TX3 (Dec 02)
    intraday_round = 1

    def pos_responder(req: urllib.request.Request) -> tuple[int, dict[str, Any]]:
        path = urllib.parse.urlsplit(req.full_url).path
        if path == "/v1/intraday":
            if intraday_round == 1:
                return 200, {
                    "items": [
                        {"tx": {"id": "TX1", "date": "2026-12-01"}, "amount": 100, "channel": "pos"},
                        {"tx": {"id": "TX2", "date": "2026-12-02"}, "amount": 200, "channel": "pos"},
                        {"tx": {"id": "TX3", "date": "2026-12-02"}, "amount": 300, "channel": "app"},
                    ]
                }
            return 200, {
                "items": [
                    {"tx": {"id": "TX1", "date": "2026-12-01"}, "amount": 150, "channel": "pos"},
                    {"tx": {"id": "TX4", "date": "2026-12-01"}, "amount": 400, "channel": "web"},
                ]
            }
        # /v1/eod -> authoritative replacement ONLY for 2026-12-02
        return 200, {
            "items": [
                {"tx": {"id": "TX2_FINAL", "date": "2026-12-02"}, "amount": 999, "channel": "eod"},
            ]
        }

    live_opener, _ = _make_mock_opener(pos_responder)

    run_a1 = run_integration_flow_now(ctxs["owner"], flow_a_id, opener=live_opener)
    assert run_a1.ok and run_a1.data is not None
    assert run_a1.data["batch"]["write_mode"] == "UPSERT"
    assert run_a1.data["summary"]["inserted_rows"] == 3

    # Second run of Flow A (UPSERT): updates TX1 (100 -> 150) & inserts TX4
    intraday_round = 2
    run_a2 = run_integration_flow_now(ctxs["owner"], flow_a_id, opener=live_opener)
    assert run_a2.ok and run_a2.data is not None
    assert run_a2.data["summary"]["updated_rows"] == 1
    assert run_a2.data["summary"]["inserted_rows"] == 1
    assert run_a2.data["row_count_cached"] == 4

    # 6. Now run Flow B (REPLACE_RANGE on 2026-12-02):
    # Deletes TX2 & TX3 on 2026-12-02, inserts TX2_FINAL, while keeping TX1 (150) & TX4 (400) on 2026-12-01!
    run_b = run_integration_flow_now(ctxs["owner"], flow_b_id, opener=live_opener)
    assert run_b.ok and run_b.data is not None
    assert run_b.data["batch"]["write_mode"] == "REPLACE_RANGE"
    assert run_b.data["summary"]["deleted_rows"] == 2
    assert run_b.data["summary"]["inserted_rows"] == 1
    assert run_b.data["row_count_cached"] == 3

    final_sample = query_dataset_sample(ctxs["owner"], ds_id, limit=50)
    assert final_sample.ok and final_sample.data is not None
    by_id = {r["TXN_ID"]: r for r in final_sample.data["rows"]}
    assert set(by_id.keys()) == {"TX1", "TX4", "TX2_FINAL"}
    assert str(by_id["TX1"]["AMOUNT"]).startswith("150")
    assert str(by_id["TX2_FINAL"]["AMOUNT"]).startswith("999")

    # Execution history lists all 3 batches
    hist = list_flow_executions(ctxs["owner"])
    assert hist.ok and hist.data is not None
    assert len(hist.data) == 3

    # Also verify get_integration_flow & list_integration_flows & update_integration_flow
    fl_list = list_integration_flows(ctxs["owner"], dataset_id=ds_id)
    assert fl_list.ok and fl_list.data is not None and len(fl_list.data) == 2

    fl_detail = get_integration_flow(ctxs["owner"], flow_a_id)
    assert fl_detail.ok and fl_detail.data is not None
    assert fl_detail.data["code"] == "FLOW_POS_INTRADAY_UPSERT"

    fl_upd = update_integration_flow(
        ctxs["owner"],
        flow_a_id,
        {"schedule_enabled": False, "row_version": fl_detail.data["row_version"]},
    )
    assert fl_upd.ok and fl_upd.data is not None
    assert fl_upd.data["next_run_at"] is None


def test_post_actions_trigger_run_and_worker_cron_scheduler_lock_safety(
    int_env: tuple[Engine, dict[str, Ctx]],
) -> None:
    engine, ctxs = int_env
    now = datetime(2026, 12, 5, 3, 0, 0)
    tpl_id, batch_def_id = _seed_template_and_batch_for_post_actions(engine, now)

    ds_res = create_dataset(ctxs["admin"], _sales_hub_dataset_payload())
    assert ds_res.ok and ds_res.data is not None
    ds_id = int(ds_res.data["id"])

    # 1. Webhook-backed flow with TRIGGER_TEMPLATE_RUN executed via execute_flow_with_records
    wh_flow_res = create_integration_flow(
        ctxs["admin"],
        {
            "code": "FLOW_WH_AUTO_RECON",
            "name": "Webhook nạp xong chạy đối soát đơn",
            "source_type": "WEBHOOK",
            "target_dataset_id": ds_id,
            "write_mode": "APPEND",
            "field_mapping": [
                {"source": "id", "target": "TXN_ID"},
                {"source": "date", "target": "SALE_DATE"},
                {"source": "amt", "target": "AMOUNT"},
            ],
            "post_action_type": "TRIGGER_TEMPLATE_RUN",
            "post_action_config": {"template_id": tpl_id, "range_source": "PAYLOAD_MIN_MAX"},
        },
        now_utc=now,
    )
    assert wh_flow_res.ok and wh_flow_res.data is not None
    wh_flow_id = int(wh_flow_res.data["id"])

    exec_res = execute_flow_with_records(
        wh_flow_id,
        [
            {"id": "W1", "date": "2026-12-03", "amt": "500.00"},
            {"id": "W2", "date": "2026-12-04", "amt": "750.00"},
        ],
        actor="webhook",
        source_type_override="WEBHOOK",
        source_ref="evt_001",
        now_utc=now,
        engine=engine,
    )
    assert exec_res["batch"]["status"] == "DONE"
    assert exec_res["post_action_result"] is not None
    assert exec_res["post_action_result"]["coalesced"] is False
    triggered_run_id = int(exec_res["post_action_result"]["run_id"])

    with engine.connect() as conn:
        run_row = conn.execute(select(recon_run).where(recon_run.c.ID == triggered_run_id)).mappings().one()
        assert run_row["STATUS"] == "QUEUED"
        assert run_row["FILE_ID"] is None
        assert run_row["PARAMS_JSON"]["dataset_table"] == "RECON_DS_SALES_HUB"
        q_row = (
            conn.execute(select(recon_run_queue).where(recon_run_queue.c.RUN_ID == triggered_run_id)).mappings().one()
        )
        assert q_row["STATUS"] == "READY"

    # Burst event 2 for same window while first run is still QUEUED+READY -> coalesces into triggered_run_id!
    exec_burst = execute_flow_with_records(
        wh_flow_id,
        [
            {"id": "W3", "date": "2026-12-03", "amt": "100.00"},
            {"id": "W4", "date": "2026-12-04", "amt": "200.00"},
        ],
        actor="webhook",
        source_type_override="WEBHOOK",
        source_ref="evt_002",
        now_utc=now + timedelta(seconds=2),
        engine=engine,
    )
    assert exec_burst["post_action_result"] is not None
    assert exec_burst["post_action_result"]["coalesced"] is True
    assert int(exec_burst["post_action_result"]["run_id"]) == triggered_run_id
    with engine.connect() as conn:
        assert len(conn.execute(select(recon_run)).all()) == 1

    # Once first run transitions to RUNNING/DONE, a new event enqueues a fresh run (coalesced=False)
    with engine.begin() as conn:
        conn.execute(recon_run.update().where(recon_run.c.ID == triggered_run_id).values(STATUS="DONE"))
        conn.execute(recon_run_queue.update().where(recon_run_queue.c.RUN_ID == triggered_run_id).values(STATUS="DONE"))
    exec_after_done = execute_flow_with_records(
        wh_flow_id,
        [
            {"id": "W5", "date": "2026-12-03", "amt": "300.00"},
            {"id": "W6", "date": "2026-12-04", "amt": "400.00"},
        ],
        actor="webhook",
        source_type_override="WEBHOOK",
        source_ref="evt_003",
        now_utc=now + timedelta(minutes=5),
        engine=engine,
    )
    assert exec_after_done["post_action_result"] is not None
    assert exec_after_done["post_action_result"]["coalesced"] is False
    assert int(exec_after_done["post_action_result"]["run_id"]) != triggered_run_id

    # 2. Scheduled REST_API flow with TRIGGER_BATCH_RUN + Worker Scheduler & Stale Lock Recovery
    conn_res = create_api_connector(
        ctxs["admin"],
        {"code": "SCHED_API", "name": "Scheduled API", "base_url": "https://93.184.216.34"},
    )
    assert conn_res.ok and conn_res.data is not None
    conn_id = int(conn_res.data["id"])

    # Created at 03:00 UTC (= 10:00 VN); cron "15 * * * *" -> NEXT_RUN_AT = 03:15 UTC (10:15 VN)
    sched_flow_res = create_integration_flow(
        ctxs["admin"],
        {
            "code": "FLOW_SCHED_BATCH",
            "name": "Luồng lập lịch kích hoạt Batch",
            "source_type": "REST_API",
            "api_connector_id": conn_id,
            "source_config": {"endpoint_path": "/v1/sched", "records_json_path": "$.rows"},
            "target_dataset_id": ds_id,
            "write_mode": "UPSERT",
            "field_mapping": [
                {"source": "id", "target": "TXN_ID"},
                {"source": "date", "target": "SALE_DATE"},
                {"source": "amt", "target": "AMOUNT"},
            ],
            "schedule_enabled": True,
            "cron_expr": "15 * * * *",
            "post_action_type": "TRIGGER_BATCH_RUN",
            "post_action_config": {"batch_def_id": batch_def_id, "window_days": 1},
        },
        now_utc=now,
    )
    assert sched_flow_res.ok and sched_flow_res.data is not None
    sched_flow_id = int(sched_flow_res.data["id"])
    assert sched_flow_res.data["next_run_at"] == "2026-12-05T03:15:00"

    sched_opener, _ = _make_mock_opener(
        lambda req: (200, {"rows": [{"id": "S1", "date": "2026-12-05", "amt": "1200"}]})
    )

    # Before due time (03:10 UTC) -> 0 flows claimed
    assert (
        claim_and_run_due_flows(
            "worker-1",
            now_utc=datetime(2026, 12, 5, 3, 10, 0),
            opener=sched_opener,
            engine=engine,
        )
        == 0
    )

    # Simulate an active non-stale lock held 5 minutes ago -> skipped (0 claimed)
    due_ts = datetime(2026, 12, 5, 3, 16, 0)
    with engine.begin() as conn:
        conn.execute(
            recon_integration_flow.update()
            .where(recon_integration_flow.c.ID == sched_flow_id)
            .values(LOCKED_BY="other-worker", LOCKED_AT=due_ts - timedelta(minutes=5))
        )
    assert (
        claim_and_run_due_flows(
            "worker-1",
            now_utc=due_ts,
            opener=sched_opener,
            engine=engine,
        )
        == 0
    )

    # Simulate a STALE lock (> 15 minutes old) -> recovered, executed, NEXT_RUN_AT advanced to 04:15 UTC, lock cleared!
    with engine.begin() as conn:
        conn.execute(
            recon_integration_flow.update()
            .where(recon_integration_flow.c.ID == sched_flow_id)
            .values(LOCKED_BY="crashed-worker", LOCKED_AT=due_ts - timedelta(minutes=20))
        )
    claimed = claim_and_run_due_flows(
        "worker-1",
        now_utc=due_ts,
        opener=sched_opener,
        engine=engine,
    )
    assert claimed == 1

    # Immediate second poll at same timestamp claims 0 because NEXT_RUN_AT advanced to 04:15:00
    assert (
        claim_and_run_due_flows(
            "worker-2",
            now_utc=due_ts,
            opener=sched_opener,
            engine=engine,
        )
        == 0
    )

    with engine.connect() as conn:
        updated_flow = (
            conn.execute(select(recon_integration_flow).where(recon_integration_flow.c.ID == sched_flow_id))
            .mappings()
            .one()
        )
        assert updated_flow["LOCKED_BY"] is None
        assert updated_flow["LOCKED_AT"] is None
        assert updated_flow["NEXT_RUN_AT"] == datetime(2026, 12, 5, 4, 15, 0)

        batch_runs = conn.execute(select(recon_batch_run)).mappings().all()
        assert len(batch_runs) == 1
        assert batch_runs[0]["BATCH_DEF_ID"] == batch_def_id
        assert batch_runs[0]["STATUS"] == "RUNNING"
        assert batch_runs[0]["CNT_ITEMS"] == 1

        batches = (
            conn.execute(select(recon_ingest_batch).where(recon_ingest_batch.c.FLOW_ID == sched_flow_id))
            .mappings()
            .all()
        )
        assert len(batches) == 1
        assert batches[0]["STATUS"] == "DONE"

    # If batch_def's template has NO ACTIVE version, TRIGGER_BATCH_RUN fails cleanly with BATCH_TEMPLATE_NOT_ACTIVE
    # without leaving an orphaned RUNNING batch_run row!
    with engine.begin() as conn:
        conn.execute(recon_template_version.update().values(STATUS="DRAFT"))
    from app.schemas.errors import ServiceError as _SvcErr

    with pytest.raises(_SvcErr) as exc_info:
        execute_flow_with_records(
            sched_flow_id,
            [{"id": "S2", "date": "2026-12-05", "amt": "50"}],
            actor="worker-1",
            now_utc=due_ts,
            engine=engine,
        )
    assert exc_info.value.code == ErrorCode.BATCH_TEMPLATE_NOT_ACTIVE
    with engine.connect() as conn:
        assert len(conn.execute(select(recon_batch_run)).all()) == 1


def test_multi_provider_oauth2_fallback_post_body_pagination_and_auto_dataset_discovery(
    int_env: tuple[Engine, dict[str, Ctx]],
) -> None:
    """Kiểm thử OAuth2 AUTO fallback (Basic -> Post), root probe, POST JSON pagination & tự động tạo Dataset từ API."""
    engine, ctxs = int_env

    def cloud_api_responder(req: urllib.request.Request) -> tuple[int, dict[str, Any] | str]:
        parsed = urllib.parse.urlsplit(req.full_url)
        raw_post = req.data if isinstance(req.data, bytes) else b""

        # IDP yêu cầu client_secret_post (trả 401 nếu nhận Basic header)
        if parsed.path == "/idp/token":
            auth_hdr = req.get_header("Authorization") or req.headers.get("Authorization")
            if auth_hdr:
                return 401, {"error": "invalid_client_auth_method"}
            form = dict(urllib.parse.parse_qsl(raw_post.decode("utf-8")))
            if form.get("client_id") == "post_cid" and form.get("client_secret") == "post_sec_test":
                return 200, {"access_token": "tok_from_post_fallback"}
            return 401, {"error": "unauthorized"}

        # Root path của API gateway trả 302 redirect sang trang đăng nhập web (giống Oracle APEX/ORDS)
        if parsed.path in ("", "/ords/gateway"):
            return 302, {"message": "redirect to web login"}

        # Endpoint POST phân trang trong JSON body theo page_number (cỡ trang cố định phía server = 2)
        if parsed.path == "/ords/gateway/v1/assets":
            auth_hdr = req.get_header("Authorization") or req.headers.get("Authorization")
            assert auth_hdr == "Bearer tok_from_post_fallback"
            body_json = json.loads(raw_post.decode("utf-8"))
            assert "page_size" not in body_json
            assert body_json["operating_unit"] == "NDV"
            pno = int(body_json["page_number"])
            if pno == 10:
                return 200, {
                    "items": [
                        {
                            "asset_number": "00101",
                            "operating_unit": "NDV",
                            "depr_amt": 1200.5,
                            "depr_date": "2026-11-30",
                        },
                        {
                            "asset_number": "00102",
                            "operating_unit": "NDV",
                            "depr_amt": 2400.0,
                            "depr_date": "2026-11-30",
                        },
                    ]
                }
            if pno == 11:
                return 200, {
                    "items": [
                        {
                            "asset_number": "00103",
                            "operating_unit": "NDV",
                            "depr_amt": 800.25,
                            "depr_date": "2026-11-30",
                        },
                    ]
                }
            return 200, {"items": []}

        return 404, {"error": "not found"}

    opener, _ = _make_mock_opener(cloud_api_responder)

    conn_res = create_api_connector(
        ctxs["owner"],
        {
            "code": "CLOUD_GATEWAY",
            "name": "Cloud REST Gateway",
            "base_url": "https://93.184.216.34/ords/gateway",
            "auth_type": "OAUTH2_CLIENT_CREDENTIALS",
            "auth_config": {
                "token_url": "https://93.184.216.34/idp/token",
                "client_id": "post_cid",
                "client_secret": "post_sec_test",
                "client_auth_method": "AUTO",
            },
        },
    )
    assert conn_res.ok and conn_res.data is not None
    cid = int(conn_res.data["id"])
    assert conn_res.data["auth_meta"]["client_id"] == "post_cid"
    assert "post_sec_test" not in json.dumps(conn_res.data)

    # Partial update of scope without resending client_secret preserves encrypted secret
    upd_meta = update_api_connector(
        ctxs["owner"],
        cid,
        {
            "auth_type": "OAUTH2_CLIENT_CREDENTIALS",
            "auth_config": {
                "token_url": "https://93.184.216.34/idp/token",
                "client_id": "post_cid",
                "scope": "assets:read",
            },
            "row_version": 1,
        },
    )
    assert upd_meta.ok and upd_meta.data is not None
    assert upd_meta.data["auth_meta"]["scope"] == "assets:read"

    # Root probe '/' succeeds via OAuth2 token verification even though GET /ords/gateway returns 404
    probe = test_api_connector(ctxs["owner"], cid, endpoint_path="/", opener=opener)
    assert probe.ok and probe.data is not None
    assert probe.data["oauth_token_verified"] is True

    # One-click Cloud Discovery: auto-detects $.items, auto-creates Dataset table, maps lowercase keys -> UPPERCASE cols
    disc = discover_and_prepare_rest_flow(
        ctxs["owner"],
        api_connector_id=cid,
        source_config={
            "endpoint_path": "/v1/assets",
            "method": "POST",
            "records_json_path": "AUTO",
            "pagination_mode": "PAGE",
            "page_param": "page_number",
            "body_template": {"init_data": "Y", "operating_unit": "NDV", "page_number": 10},
        },
        target_dataset_id=None,
        flow_code_hint="FLOW_ASSETS_NDV",
        flow_name_hint="Khấu hao tài sản NDV",
        opener=opener,
    )
    assert disc.ok and disc.data is not None
    assert disc.data["created_new_dataset"] is True
    assert disc.data["discovered_records_path"] == "$.items"
    assert disc.data["valid_rows"] == 2
    auto_ds_id = int(disc.data["dataset_id"])

    # Save & Run full multi-page POST JSON pagination (pages 10 -> 11 -> 12 empty => 3 rows total)
    fl_res = create_integration_flow(
        ctxs["owner"],
        {
            "code": "FLOW_ASSETS_NDV",
            "name": "Khấu hao tài sản NDV",
            "source_type": "REST_API",
            "api_connector_id": cid,
            "target_dataset_id": auto_ds_id,
            "write_mode": "TRUNCATE_LOAD",
            "source_config": {
                "endpoint_path": "/v1/assets",
                "method": "POST",
                "records_json_path": "AUTO",
                "pagination_mode": "PAGE",
                "page_param": "page_number",
                "page_size": 100,  # lớn hơn 2 dòng/trang của server nhưng vẫn quét đủ trang 10 & 11
                "body_template": {"init_data": "Y", "operating_unit": "NDV", "page_number": 10},
            },
        },
    )
    assert fl_res.ok and fl_res.data is not None
    run_res = run_integration_flow_now(ctxs["owner"], int(fl_res.data["id"]), opener=opener)
    assert run_res.ok and run_res.data is not None
    assert run_res.data["summary"]["inserted_rows"] == 3

    sample = query_dataset_sample(ctxs["owner"], auto_ds_id, limit=10)
    assert sample.ok and sample.data is not None
    assert sorted(r["ASSET_NUMBER"] for r in sample.data["rows"]) == ["00101", "00102", "00103"]


def test_session_token_abp_tenant_header_and_json_inspector(
    int_env: tuple[Engine, dict[str, Ctx]],
) -> None:
    """Kiểm thử xác thực SESSION_TOKEN (ABP TokenAuth + Abp.TenantId header + $.result.accessToken) & xem JSON trực tiếp."""
    _engine, ctxs = int_env
    issued_jwt = (
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
        ".eyJ0ZW5hbnRJZCI6MiwidXNlcklkIjo3fQ"
        ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
    )

    def abp_responder(req: urllib.request.Request) -> tuple[int, dict[str, Any]]:
        parsed = urllib.parse.urlsplit(req.full_url)
        hdrs = {k.lower(): v for k, v in req.header_items()}
        # Header có dấu chấm Abp.TenantId phải có mặt ở CẢ bước Login lẫn bước lấy dữ liệu
        assert hdrs.get("abp.tenantid") == "2"

        if parsed.path == "/api/TokenAuth/Authenticate":
            raw_post = req.data if isinstance(req.data, bytes) else b""
            creds = json.loads(raw_post.decode("utf-8"))
            assert creds == {"userNameOrEmailAddress": "svc_admin", "password": "synthetic_pw_value_99"}
            return 200, {
                "result": {
                    "accessToken": issued_jwt,
                    "expireInSeconds": 3600,
                },
                "success": True,
                "__abp": True,
            }

        if parsed.path == "/api/services/app/WorkOrder/GetAll":
            assert hdrs.get("authorization") == f"Bearer {issued_jwt}"
            return 200, {
                "result": {
                    "totalCount": 2,
                    "items": [
                        {"woCode": "WO-01", "cost": 500},
                        {"woCode": "WO-02", "cost": 750},
                    ],
                },
                "success": True,
            }

        return 404, {"error": "not found"}

    opener, _ = _make_mock_opener(abp_responder)

    c_res = create_api_connector(
        ctxs["owner"],
        {
            "code": "CMMS_ABP_TEST",
            "name": "CMMS Session Token Test",
            "base_url": "https://93.184.216.34",
            "auth_type": "SESSION_TOKEN",
            "default_headers": {"Abp.TenantId": "2"},
            "auth_config": {
                "login_url": "https://93.184.216.34/api/TokenAuth/Authenticate",
                "login_method": "POST",
                "login_content_type": "JSON",
                "login_body": '{"userNameOrEmailAddress": "svc_admin", "password": "synthetic_pw_value_99"}',
                "token_extract_path": "AUTO",
                "location": "HEADER",
                "key_name": "Authorization",
                "token_prefix": "Bearer ",
            },
        },
    )
    assert c_res.ok and c_res.data is not None
    cid = int(c_res.data["id"])
    serialized_conn = json.dumps(c_res.data)
    assert "synthetic_pw_value_99" not in serialized_conn
    assert "svc_admin" not in serialized_conn
    assert "login_body" not in c_res.data["auth_meta"]
    assert c_res.data["auth_meta"]["has_login_body"] is True
    assert c_res.data["auth_meta"]["login_url"] == "https://93.184.216.34/api/TokenAuth/Authenticate"

    # Cập nhật bán phần đổi token_extract_path không gửi lại login_body vẫn bảo toàn login_body đã mã hóa
    upd = update_api_connector(
        ctxs["owner"],
        cid,
        {
            "auth_type": "SESSION_TOKEN",
            "auth_config": {
                "login_url": "https://93.184.216.34/api/TokenAuth/Authenticate",
                "token_extract_path": "AUTO",
            },
            "row_version": 1,
        },
    )
    assert upd.ok and upd.data is not None

    # 1. Inspect JSON ở Tab Kết nối REST API -> gọi Login URL, nhận diện $.result.accessToken, che bớt JWT trong json_text
    insp_conn = inspect_api_connector_json(ctxs["owner"], connector_id=cid, endpoint_path="/", opener=opener)
    assert insp_conn.ok and insp_conn.data is not None
    assert insp_conn.data["resolved_token_path"] == "$.result.accessToken"
    assert any(c["path"] == "$.result.accessToken" for c in insp_conn.data["token_candidates"])
    assert issued_jwt not in insp_conn.data["json_text"]

    # 2. Kiểm tra kết nối ở "/" xác nhận lấy Session Token thành công
    probe = test_api_connector(ctxs["owner"], cid, endpoint_path="/", opener=opener)
    assert probe.ok and probe.data is not None
    assert probe.data["oauth_token_verified"] is True
    assert probe.data["resolved_token_path"] == "$.result.accessToken"

    # 3. Xem JSON gốc ở Tab Luồng tích hợp -> tự đăng nhập lấy Token rồi gọi API dữ liệu kèm Abp.TenantId + Bearer
    insp_flow = fetch_flow_raw_json_preview(
        ctxs["owner"],
        api_connector_id=cid,
        source_config={
            "endpoint_path": "/api/services/app/WorkOrder/GetAll",
            "method": "GET",
            "records_json_path": "AUTO",
        },
        opener=opener,
    )
    assert insp_flow.ok and insp_flow.data is not None
    assert insp_flow.data["discovered_records_path"] == "$.result.items"
    assert insp_flow.data["record_count"] == 2
    assert "WO-01" in insp_flow.data["json_text"]


def test_token_cache_ttl_jwt_exp_invalidation_and_reactive_401_refresh(
    int_env: tuple[Engine, dict[str, Ctx]],
) -> None:
    """Kiểm thử Token Cache (expires_in / expireInSeconds / JWT exp / custom path), xóa cache khi update và tự xin lại khi gặp HTTP 401."""
    import time

    from app.schemas.integration import ApiAuthSecretConfig

    engine, ctxs = int_env

    # 1. Unit assertions cho bộ trích xuất TTL & đệm an toàn 60s
    now_ep = 1_800_000_000.0
    ttl_1, z1 = _extract_token_ttl_seconds({"expires_in": 3600}, "opaque_tok", now_epoch=now_ep)
    assert ttl_1 == 3600.0 and z1 is False
    assert _compute_effective_cache_ttl(ttl_1) == 3540.0

    ttl_abp, _ = _extract_token_ttl_seconds({"result": {"expireInSeconds": 60}}, "opaque_tok", now_epoch=now_ep)
    assert ttl_abp == 60.0
    assert _compute_effective_cache_ttl(ttl_abp) == 55.0

    # JWT exp (không có expires_in trong JSON body)
    hdr_b64 = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').decode("ascii").rstrip("=")
    pay_b64 = (
        base64.urlsafe_b64encode(json.dumps({"sub": "svc", "exp": int(now_ep + 900)}).encode("utf-8"))
        .decode("ascii")
        .rstrip("=")
    )
    jwt_with_exp = f"{hdr_b64}.{pay_b64}.sig_placeholder_12345678"
    ttl_jwt, _ = _extract_token_ttl_seconds({"token": jwt_with_exp}, jwt_with_exp, now_epoch=now_ep)
    assert ttl_jwt == pytest.approx(900.0)
    assert _compute_effective_cache_ttl(ttl_jwt) == pytest.approx(840.0)

    # Custom token_expires_path & fallback 300s cho opaque token
    custom_cfg = ApiAuthSecretConfig(
        login_url="https://93.184.216.34/login",
        token_expires_path="$.meta.ttlSeconds",
    )
    ttl_custom, _ = _extract_token_ttl_seconds(
        {"meta": {"ttlSeconds": 1200}},
        "opaque_tok",
        custom_cfg,
        now_epoch=now_ep,
    )
    assert ttl_custom == 1200.0

    ttl_fallback, _ = _extract_token_ttl_seconds(
        {"token": "opaque_no_exp_field"}, "opaque_no_exp_field", now_epoch=now_ep
    )
    assert ttl_fallback == 300.0

    # 2. End-to-end cache reuse across runs + Reactive 401 refresh + cache clear on update_api_connector
    login_count = 0
    revoked_tokens: set[str] = set()

    def session_api_responder(req: urllib.request.Request) -> tuple[int, dict[str, Any]]:
        nonlocal login_count
        parsed = urllib.parse.urlsplit(req.full_url)
        qs = dict(urllib.parse.parse_qsl(parsed.query))
        if parsed.path == "/auth/login":
            login_count += 1
            # Trả Opaque Session Token KHÔNG có trường hạn sử dụng -> dùng cache dự phòng 300s + Reactive 401
            return 200, {"session_token": f"opaque_sid_v{login_count}"}

        if parsed.path == "/v1/orders":
            tok = qs.get("sid", "")
            if not tok or tok in revoked_tokens:
                return 401, {"error": "session_expired"}
            pno = int(qs.get("page", "1"))
            if pno == 1:
                return 200, {"items": [{"id": "O1"}, {"id": "O2"}], "pagination": {"total_pages": 2, "has_next": True}}
            if pno == 2:
                # Thu hồi token v1 ngay trước trang 2 để ép Reactive 401 Refresh giữa chừng!
                if tok == "opaque_sid_v1":
                    revoked_tokens.add("opaque_sid_v1")
                    return 401, {"error": "revoked_mid_pagination"}
                return 200, {"items": [{"id": "O3"}], "pagination": {"total_pages": 2, "has_next": False}}
            return 200, {"items": []}

        return 404, {"error": "not_found"}

    opener, _ = _make_mock_opener(session_api_responder)
    c_res = create_api_connector(
        ctxs["owner"],
        {
            "code": "OPAQUE_SID_API",
            "name": "Opaque Session Query API",
            "base_url": "https://93.184.216.34",
            "auth_type": "SESSION_TOKEN",
            "auth_config": {
                "login_url": "https://93.184.216.34/auth/login",
                "location": "QUERY",
                "key_name": "sid",
            },
        },
    )
    assert c_res.ok and c_res.data is not None
    cid = int(c_res.data["id"])

    # Lần gọi 1: Trang 1 lấy v1 (login_count=1); Trang 2 bị 401 -> tự xóa cache, xin v2 (login_count=2) và lấy đủ O1, O2, O3!
    r1 = fetch_connector_records(
        cid,
        {
            "endpoint_path": "/v1/orders",
            "records_json_path": "$.items",
            "pagination_mode": "PAGE",
            "page_size": 2,
            "concurrency": 1,
        },
        retry_backoff_base=0.0,
        opener=opener,
        engine=engine,
    )
    assert [r["id"] for r in r1.records] == ["O1", "O2", "O3"]
    assert login_count == 2
    # Đảm bảo URL trong page_traces đã che query auth sid=*** và không lộ opaque_sid_v*
    for tr in r1.page_traces:
        assert "opaque_sid_v" not in tr["request_url"]
        assert "sid=%2A%2A%2A" in tr["request_url"] or "sid=***" in urllib.parse.unquote(tr["request_url"])

    # Lần gọi 2 ngay lập tức: dùng lại token v2 từ _TOKEN_CACHE -> login_count giữ nguyên == 2!
    r2 = fetch_connector_records(
        cid,
        {
            "endpoint_path": "/v1/orders",
            "records_json_path": "$.items",
            "pagination_mode": "PAGE",
            "page_size": 2,
        },
        retry_backoff_base=0.0,
        opener=opener,
        engine=engine,
    )
    assert [r["id"] for r in r2.records] == ["O1", "O2", "O3"]
    assert login_count == 2

    # Khi update_api_connector -> xóa cache của connector đó -> lần gọi tiếp theo xin token v3 (login_count == 3)
    upd = update_api_connector(ctxs["owner"], cid, {"timeout_sec": 45, "row_version": 1})
    assert upd.ok
    _ = time.monotonic()
    r3 = fetch_connector_records(
        cid,
        {
            "endpoint_path": "/v1/orders",
            "records_json_path": "$.items",
            "pagination_mode": "PAGE",
            "page_size": 2,
        },
        retry_backoff_base=0.0,
        opener=opener,
        engine=engine,
    )
    assert [r["id"] for r in r3.records] == ["O1", "O2", "O3"]
    assert login_count == 3


def test_http_retry_and_async_flow_online_request_logs_and_progress(
    int_env: tuple[Engine, dict[str, Ctx]],
) -> None:
    """Kiểm thử HTTP retry (503 -> thành công & hết lượt retry -> FAILED), chạy nền start_integration_flow_async, tiến độ & RECON_FLOW_REQUEST_LOG."""
    import threading
    import time

    from app.db.metadata import recon_flow_request_log

    engine, ctxs = int_env

    ds_res = create_dataset(ctxs["owner"], _sales_hub_dataset_payload())
    assert ds_res.ok and ds_res.data is not None
    ds_id = int(ds_res.data["id"])

    conn_res = create_api_connector(
        ctxs["owner"],
        {"code": "FLAKY_GW", "name": "Flaky Partner API", "base_url": "https://93.184.216.34"},
    )
    assert conn_res.ok and conn_res.data is not None
    conn_id = int(conn_res.data["id"])

    page2_gate = threading.Event()
    page2_entered = threading.Event()
    page3_attempts = 0
    fail_forever = False

    def flaky_paged_responder(req: urllib.request.Request) -> tuple[int, dict[str, Any]]:
        nonlocal page3_attempts
        raw_post = req.data if isinstance(req.data, bytes) else b"{}"
        body = json.loads(raw_post.decode("utf-8") or "{}")
        pno = int(body.get("page_number", 1))

        if fail_forever and pno == 2:
            return 503, {"error": "service_unavailable_permanent"}

        if pno == 2:
            page2_entered.set()
            page2_gate.wait(timeout=3.0)

        if pno == 3:
            page3_attempts += 1
            if page3_attempts < 3:
                return 503, {"error": f"temporary_overload_{page3_attempts}"}

        rows_by_page = {
            1: [{"id": "TX-01", "date": "2026-12-06", "amt": 100}, {"id": "TX-02", "date": "2026-12-06", "amt": 200}],
            2: [{"id": "TX-03", "date": "2026-12-06", "amt": 300}, {"id": "TX-04", "date": "2026-12-06", "amt": 400}],
            3: [{"id": "TX-05", "date": "2026-12-06", "amt": 500}],
        }
        items = rows_by_page.get(pno, [])
        return 200, {
            "data": items,
            "pagination": {
                "total_pages": 3,
                "total_records": 5,
                "has_next": pno < 3,
            },
        }

    opener, _ = _make_mock_opener(flaky_paged_responder)

    fl_res = create_integration_flow(
        ctxs["owner"],
        {
            "code": "FLOW_ASYNC_TRACE",
            "name": "Luồng kiểm thử Async & Request Trace",
            "source_type": "REST_API",
            "api_connector_id": conn_id,
            "target_dataset_id": ds_id,
            "write_mode": "APPEND",
            "field_mapping": [
                {"source": "id", "target": "TXN_ID"},
                {"source": "date", "target": "SALE_DATE"},
                {"source": "amt", "target": "AMOUNT"},
            ],
            "source_config": {
                "endpoint_path": "/v1/sales/search",
                "method": "POST",
                "body_template": {"org": "NDV", "page_number": 1},
                "records_json_path": "$.data",
                "pagination_mode": "PAGE",
                "page_param": "page_number",
                "next_cursor_json_path": "$.pagination.has_next",
                "page_size": 2,
                "max_retries": 5,
                "concurrency": 2,
            },
        },
    )
    assert fl_res.ok and fl_res.data is not None
    flow_id = int(fl_res.data["id"])

    # 1. Khởi chạy bất đồng bộ -> trả ngay PROCESSING + batch_id
    start_res = start_integration_flow_async(
        ctxs["owner"],
        flow_id,
        opener=opener,
        retry_backoff_base=0.0,
    )
    assert start_res.ok and start_res.data is not None
    batch_id = int(start_res.data["batch_id"])
    assert start_res.data["status"] == "PROCESSING"

    # Đợi luồng vào Trang 2 -> kiểm tra tiến độ ONLINE & request_logs ONLINE khi đang PROCESSING!
    assert page2_entered.wait(timeout=3.0)
    prog_mid = get_flow_run_progress(ctxs["owner"], batch_id)
    assert prog_mid.ok and prog_mid.data is not None
    assert prog_mid.data["status"] == "PROCESSING"
    assert prog_mid.data["pages_fetched"] >= 1
    assert prog_mid.data["total_pages"] == 3
    assert prog_mid.data["total_records"] == 5
    assert prog_mid.data["percent"] is not None and 0 < prog_mid.data["percent"] <= 99.0

    # Gọi lại lần 2 khi đang chạy -> bị chặn bởi FLOW_LOCKED
    dup_start = start_integration_flow_async(ctxs["owner"], flow_id, opener=opener)
    assert not dup_start.ok
    assert dup_start.code == ErrorCode.FLOW_LOCKED

    detail_mid = get_flow_execution_detail(ctxs["owner"], batch_id)
    assert detail_mid.ok and detail_mid.data is not None
    assert len(detail_mid.data["request_logs"]) >= 2
    # Trang 1 đã DONE, Trang 2 đang CALLING trực tuyến!
    by_seq_mid = {it["seq_no"]: it for it in detail_mid.data["request_logs"]}
    assert by_seq_mid[1]["status"] == "DONE"
    assert by_seq_mid[2]["status"] in ("CALLING", "DONE")

    # Mở cổng cho Trang 2 & Trang 3 (Trang 3 lỗi 503 hai lần rồi thành công ở lần thử thứ 3)
    page2_gate.set()
    deadline = time.monotonic() + 5.0
    final_prog: dict[str, Any] = {}
    while time.monotonic() < deadline:
        pr = get_flow_run_progress(ctxs["owner"], batch_id)
        assert pr.ok and pr.data is not None
        final_prog = pr.data
        if final_prog["status"] in ("DONE", "FAILED"):
            break
        time.sleep(0.02)

    assert final_prog["status"] == "DONE", final_prog
    assert final_prog["pages_fetched"] == 3
    assert final_prog["inserted_rows"] == 5
    assert final_prog["percent"] == 100.0

    # Chỉ có ĐÚNG 1 dòng RECON_INGEST_BATCH cho lần chạy async (không sinh dòng thứ 2!)
    hist = list_flow_executions(ctxs["owner"], flow_id=flow_id)
    assert hist.ok and hist.data is not None
    assert len(hist.data) == 1
    h_row = hist.data[0]
    assert h_row["id"] == batch_id
    assert h_row["pages_fetched"] == 3
    assert h_row["total_pages_hint"] == 3
    assert h_row["total_records_hint"] == 5
    assert h_row["duration_ms"] is not None
    assert h_row["duration_label"].endswith("s")
    assert h_row["request_meta"]["method"] == "POST"
    assert h_row["request_meta"]["endpoint_path"] == "/v1/sales/search"
    assert "NDV" in h_row["request_body_summary"]

    # Kiểm tra chi tiết lịch sử & RECON_FLOW_REQUEST_LOG ghi đủ trang 1..3 kèm ATTEMPT_COUNT=3 ở trang 3
    detail_done = get_flow_execution_detail(ctxs["owner"], batch_id)
    assert detail_done.ok and detail_done.data is not None
    r_logs = detail_done.data["request_logs"]
    assert [it["seq_no"] for it in r_logs] == [1, 2, 3]
    assert [it["page_label"] for it in r_logs] == ["Trang 1 / 3", "Trang 2 / 3", "Trang 3 / 3"]
    assert r_logs[0]["rows_returned"] == 2
    assert r_logs[1]["rows_returned"] == 2
    assert r_logs[2]["rows_returned"] == 1
    assert r_logs[2]["attempt_count"] == 3
    assert "Thử lại 2/5 thành công" in (r_logs[2]["error_message"] or "")
    assert r_logs[2]["stop_reason"] == "has_next=false (dừng)"
    assert '"page_number": 3' in (r_logs[2]["request_body_json"] or "")
    assert "NDV" in detail_done.data["request_body_pretty"]

    # 2. Kịch bản lỗi hẳn sau hết lượt retry (max_retries=2 -> attempt_count=3, STATUS='FAILED', vẫn lưu log trang lỗi!)
    upd_fl = update_integration_flow(
        ctxs["owner"],
        flow_id,
        {
            "source_config": {
                "endpoint_path": "/v1/sales/search",
                "method": "POST",
                "body_template": {"org": "NDV", "page_number": 1},
                "records_json_path": "$.data",
                "pagination_mode": "PAGE",
                "page_param": "page_number",
                "next_cursor_json_path": "$.pagination.has_next",
                "page_size": 2,
                "max_retries": 2,
                "concurrency": 1,
            },
            "row_version": 1,
        },
    )
    assert upd_fl.ok
    fail_forever = True
    fail_run = run_integration_flow_now(
        ctxs["owner"],
        flow_id,
        opener=opener,
        retry_backoff_base=0.0,
    )
    assert not fail_run.ok
    assert fail_run.code == ErrorCode.API_FETCH_FAILED

    hist_after_fail = list_flow_executions(ctxs["owner"], flow_id=flow_id)
    assert hist_after_fail.ok and hist_after_fail.data is not None
    failed_batch = hist_after_fail.data[0]
    assert failed_batch["status"] == "FAILED"

    fail_detail = get_flow_execution_detail(ctxs["owner"], int(failed_batch["id"]))
    assert fail_detail.ok and fail_detail.data is not None
    f_logs = fail_detail.data["request_logs"]
    assert [it["seq_no"] for it in f_logs] == [1, 2]
    assert f_logs[0]["status"] == "DONE"
    assert f_logs[1]["status"] == "FAILED"
    assert f_logs[1]["http_status"] == 503
    assert f_logs[1]["attempt_count"] == 3
    assert "503" in (f_logs[1]["error_message"] or "")

    with engine.connect() as conn:
        db_f_logs = (
            conn.execute(
                select(recon_flow_request_log)
                .where(recon_flow_request_log.c.BATCH_ID == int(failed_batch["id"]))
                .order_by(recon_flow_request_log.c.SEQ_NO.asc())
            )
            .mappings()
            .all()
        )
        assert len(db_f_logs) == 2
        assert int(db_f_logs[1]["ATTEMPT_COUNT"]) == 3


def test_running_flow_jobs_list_and_kill_live_and_orphaned(
    int_env: tuple[Engine, dict[str, Ctx]],
) -> None:
    """Kiểm chứng theo dõi tiến trình đang chạy / treo và dừng chủ động (Kill) an toàn kèm RECON_AUDIT_LOG."""
    import threading
    import time

    engine, ctxs = int_env
    page2_entered = threading.Event()
    page2_gate = threading.Event()

    ds_res = create_dataset(
        ctxs["owner"],
        {
            "code": "DS_KILL_TEST",
            "name": "Dataset kiểm thử Kill Job",
            "default_write_mode": "APPEND",
            "columns": [
                {"col_name": "DOC_NO", "label": "Số CT", "data_type": "STRING", "is_required": True},
                {"col_name": "AMOUNT", "label": "Số tiền", "data_type": "NUMBER", "is_required": True},
            ],
        },
    )
    assert ds_res.ok and ds_res.data is not None
    ds_id = int(ds_res.data["id"])

    conn_res = create_api_connector(
        ctxs["owner"],
        {
            "code": "CONN_KILL_TEST",
            "name": "Connector Kill Test",
            "base_url": "https://93.184.216.34",
            "auth_type": "NONE",
            "timeout_sec": 10,
        },
    )
    assert conn_res.ok and conn_res.data is not None
    conn_id = int(conn_res.data["id"])

    def _slow_responder(req: urllib.request.Request) -> tuple[int, dict[str, Any]]:
        body = json.loads((req.data or b"{}").decode("utf-8"))
        pno = int(body.get("page_number") or 1)
        if pno == 1:
            return 200, {
                "data": [{"doc": "K01", "amt": 100}],
                "pagination": {"total_pages": 4, "total_records": 4, "has_next": True},
            }
        if pno == 2:
            page2_entered.set()
            page2_gate.wait(timeout=4.0)
        return 200, {
            "data": [{"doc": f"K0{pno}", "amt": 100 * pno}],
            "pagination": {"total_pages": 4, "total_records": 4, "has_next": pno < 4},
        }

    opener = urllib.request.build_opener(_MockHttpHandler(_slow_responder))

    fl_res = create_integration_flow(
        ctxs["owner"],
        {
            "code": "FLOW_KILL_LIVE",
            "name": "Luồng kiểm thử dừng giữa chừng",
            "source_type": "REST_API",
            "api_connector_id": conn_id,
            "target_dataset_id": ds_id,
            "write_mode": "APPEND",
            "field_mapping": [
                {"source": "doc", "target": "DOC_NO"},
                {"source": "amt", "target": "AMOUNT"},
            ],
            "source_config": {
                "endpoint_path": "/v1/docs",
                "method": "POST",
                "body_template": {"page_number": 1},
                "records_json_path": "$.data",
                "pagination_mode": "PAGE",
                "page_param": "page_number",
                "next_cursor_json_path": "$.pagination.has_next",
                "page_size": 1,
                "concurrency": 2,
            },
        },
    )
    assert fl_res.ok and fl_res.data is not None
    flow_id = int(fl_res.data["id"])

    # 1. Chạy nền -> hiển thị trong list_running_flow_jobs với job_state == RUNNING
    start_res = start_integration_flow_async(ctxs["owner"], flow_id, opener=opener, retry_backoff_base=0.0)
    assert start_res.ok and start_res.data is not None
    live_batch_id = int(start_res.data["batch_id"])
    assert page2_entered.wait(timeout=3.0)

    jobs_live = list_running_flow_jobs(ctxs["owner"])
    assert jobs_live.ok and jobs_live.data is not None
    assert len(jobs_live.data) == 1
    assert jobs_live.data[0]["batch_id"] == live_batch_id
    assert jobs_live.data[0]["flow_code"] == "FLOW_KILL_LIVE"
    assert jobs_live.data[0]["job_state"] == "RUNNING"

    # Phân quyền: OPERATOR không được phép kill job
    forb_kill = kill_flow_job(ctxs["operator"], batch_id=live_batch_id)
    assert not forb_kill.ok
    assert forb_kill.code == ErrorCode.FORBIDDEN

    # Chủ động Kill bởi TEMPLATE_OWNER -> báo hiệu dừng thread, xóa khóa, ghi RECON_AUDIT_LOG KILL_JOB
    kill_res = kill_flow_job(ctxs["owner"], batch_id=live_batch_id)
    assert kill_res.ok and kill_res.data is not None
    assert live_batch_id in kill_res.data["killed_batches"]
    assert kill_res.data["signalled_live"] is True

    # Giải phóng gate để thread nền thoát sạch và xác nhận KHÔNG ghi dữ liệu dở vào Dataset
    page2_gate.set()
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        rem = list_running_flow_jobs(ctxs["owner"])
        if rem.ok and rem.data == []:
            break
        time.sleep(0.02)

    after_kill_jobs = list_running_flow_jobs(ctxs["owner"])
    assert after_kill_jobs.ok and after_kill_jobs.data == []

    samp = query_dataset_sample(ctxs["owner"], ds_id)
    assert samp.ok and samp.data is not None
    assert samp.data["total_rows"] == 0

    with engine.connect() as conn:
        b_row = (
            conn.execute(select(recon_ingest_batch).where(recon_ingest_batch.c.ID == live_batch_id)).mappings().one()
        )
        assert b_row["STATUS"] == "FAILED"
        assert b_row["ERROR_CODE"] == "USER_CANCELLED"
        f_row = (
            conn.execute(select(recon_integration_flow).where(recon_integration_flow.c.ID == flow_id)).mappings().one()
        )
        assert f_row["LOCKED_BY"] is None
        aud = (
            conn.execute(
                select(recon_audit_log).where(
                    recon_audit_log.c.ENTITY == "RECON_INTEGRATION_FLOW",
                    recon_audit_log.c.ACTION == "KILL_JOB",
                )
            )
            .mappings()
            .first()
        )
        assert aud is not None

    # 2. Lô bị treo mồ côi (ORPHANED) do server dừng đột ngột -> nhận diện ORPHANED và dọn sạch 1 chạm
    stale_ts = datetime(2026, 3, 1, 1, 0, 0)
    with engine.begin() as conn:
        orphan_bid = pk_from_insert(
            conn.execute(
                recon_ingest_batch.insert().values(
                    DATASET_ID=ds_id,
                    FLOW_ID=flow_id,
                    SOURCE_TYPE="REST_API",
                    SOURCE_REF="REST_API:FLOW_KILL_LIVE",
                    WRITE_MODE="TRUNCATE_LOAD",
                    STATUS="PROCESSING",
                    PAGES_FETCHED=760,
                    TOTAL_PAGES_HINT=1301,
                    TOTAL_ROWS=0,
                    REJECTED_ROWS=0,
                    INSERTED_ROWS=0,
                    UPDATED_ROWS=0,
                    CREATED_BY="admin",
                    CREATED_AT=stale_ts,
                    STARTED_AT=stale_ts,
                )
            )
        )
        conn.execute(
            recon_integration_flow.update()
            .where(recon_integration_flow.c.ID == flow_id)
            .values(LOCKED_BY="manual:99999:admin", LOCKED_AT=stale_ts)
        )

    jobs_orphan = list_running_flow_jobs(ctxs["admin"])
    assert jobs_orphan.ok and jobs_orphan.data is not None
    assert len(jobs_orphan.data) == 1
    assert jobs_orphan.data[0]["batch_id"] == orphan_bid
    assert jobs_orphan.data[0]["job_state"] == "ORPHANED"
    assert jobs_orphan.data[0]["pages_fetched"] == 760
    assert jobs_orphan.data[0]["total_pages_hint"] == 1301

    clean_res = kill_all_orphaned_flow_jobs(ctxs["admin"])
    assert clean_res.ok and clean_res.data == {"killed_count": 1}
    assert list_running_flow_jobs(ctxs["admin"]).data == []


def test_payload_passthrough_never_overwrites_user_body_or_page_size(
    int_env: tuple[Engine, dict[str, Ctx]],
) -> None:
    """Hồi quy: không được hardcode hay lấy source_config.page_size cũ ghi đè lên payload JSON người dùng cấu hình."""
    engine, ctxs = int_env
    ds_res = create_dataset(
        ctxs["owner"],
        {
            "code": "DS_ASSET_DEP",
            "name": "Khấu hao tài sản",
            "default_write_mode": "TRUNCATE_LOAD",
            "columns": [
                {"col_name": "ASSET_NO", "label": "Mã TS", "data_type": "STRING", "is_required": True},
                {"col_name": "DEP_AMT", "label": "Khấu hao", "data_type": "NUMBER", "is_required": True},
            ],
        },
    )
    assert ds_res.ok and ds_res.data is not None
    ds_id = int(ds_res.data["id"])

    conn_res = create_api_connector(
        ctxs["owner"],
        {
            "code": "CONN_ASSET_DEP",
            "name": "Asset API",
            "base_url": "https://93.184.216.34",
            "auth_type": "NONE",
        },
    )
    assert conn_res.ok and conn_res.data is not None
    conn_id = int(conn_res.data["id"])

    received_bodies: list[dict[str, Any]] = []

    def _asset_responder(req: urllib.request.Request) -> tuple[int, dict[str, Any]]:
        sent = json.loads((req.data or b"{}").decode("utf-8"))
        received_bodies.append(sent)
        # Xác minh backend nhận Y NGUYÊN payload cấu hình (page_size=200, KHÔNG bị đè về 10 hay 100)
        assert sent["init_data"] == "Y"
        assert sent["operating_unit"] == "NDV"
        assert sent["period_name"] == ""
        assert sent["asset_number"] == "1020222"
        assert sent["page_size"] == 200
        pno = int(sent["page_number"])
        cnt = 200 if pno == 1 else 50
        rows = [{"asset": f"1020222-{pno}-{i}", "amt": 10 + i} for i in range(cnt)]
        return 200, {
            "data": rows,
            "pagination": {"total_pages": 2, "total_records": 250, "has_next": pno < 2},
        }

    opener = urllib.request.build_opener(_MockHttpHandler(_asset_responder))

    # Giả lập luồng có sẵn page_size=10 cũ trong source_config nhưng người dùng cập nhật body_template.page_size=200
    fl_res = create_integration_flow(
        ctxs["owner"],
        {
            "code": "FLOW_ASSET_PASSTHROUGH",
            "name": "Luồng kiểm thử giữ nguyên payload",
            "source_type": "REST_API",
            "api_connector_id": conn_id,
            "target_dataset_id": ds_id,
            "write_mode": "TRUNCATE_LOAD",
            "field_mapping": [
                {"source": "asset", "target": "ASSET_NO"},
                {"source": "amt", "target": "DEP_AMT"},
            ],
            "source_config": {
                "endpoint_path": "/atc/v1/asset_depreciation",
                "method": "POST",
                "body_template": {
                    "init_data": "Y",
                    "operating_unit": "NDV",
                    "period_name": "",
                    "asset_number": "1020222",
                    "page_number": 1,
                    "page_size": 200,
                },
                "records_json_path": "$.data",
                "pagination_mode": "PAGE",
                "page_param": "page_number",
                "page_size": 10,
                "next_cursor_json_path": "$.pagination.has_next",
                "concurrency": 2,
            },
        },
    )
    assert fl_res.ok and fl_res.data is not None
    fid = int(fl_res.data["id"])

    # 1. Dry-run với preview_limit=5000 trả đủ toàn bộ 200 dòng backend trả về ở trang 1 (không cắt cứng 20 hay 100)
    dry_res = dry_run_integration_flow(ctxs["owner"], fid, preview_limit=5000, opener=opener)
    assert dry_res.ok and dry_res.data is not None
    assert dry_res.data["total_rows"] == 200
    assert len(dry_res.data["preview_rows"]) == 200
    assert received_bodies[-1]["page_size"] == 200

    # 2. Chạy thật nạp đủ 250 dòng qua 2 trang với page_size=200 nguyên bản
    received_bodies.clear()
    run_res = run_integration_flow_now(ctxs["owner"], fid, opener=opener)
    assert run_res.ok and run_res.data is not None
    assert run_res.data["summary"]["inserted_rows"] == 250
    assert [b["page_number"] for b in received_bodies] == [1, 2]
    assert all(b["page_size"] == 200 for b in received_bodies)
