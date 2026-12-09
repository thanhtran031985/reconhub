"""Unit tests cho màn hình Luồng tích hợp (/integrations) — Bước 4 Tasks 121, 122, 123."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine

from app.core.config import get_settings
from app.core.context import Ctx, Role
from app.core.session import invalidate_user_session_cache
from app.db.helpers import pk_from_insert
from app.db.metadata import metadata, recon_user, recon_webhook_inbox, recon_webhook_outbox
from app.engine.catalog import invalidate_catalog_cache
from app.engine.webhook_sig import sign_webhook_payload
from app.services.dataset import create_dataset, query_dataset_sample
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache
from app.services.webhook_inbound import process_pending_webhook_inbox, receive_inbound_webhook
from app.services.webhook_outbound import emit_outbound_event


def _walk_nodes(node: Any) -> list[Any]:
    out: list[Any] = []
    if node is None or isinstance(node, (str, int, float, bool)):
        return out
    if isinstance(node, (list, tuple)):
        for item in node:
            out.extend(_walk_nodes(item))
        return out
    out.append(node)
    children = getattr(node, "children", None)
    if children is not None:
        out.extend(_walk_nodes(children))
    for prop in ("leftSection", "rightSection", "title"):
        pval = getattr(node, prop, None)
        if pval is not None and not isinstance(pval, (str, int, float, bool)):
            out.extend(_walk_nodes(pval))
    return out


def _find_by_id(root: Any, target_id: Any) -> Any | None:
    for n in _walk_nodes(root):
        if getattr(n, "id", None) == target_id:
            return n
    return None


class _MockIntegrationHttpHandler(BaseHTTPRequestHandler):
    received_pings: list[dict[str, Any]] = []

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/api/sales"):
            payload = {
                "items": [
                    {"id": "ORD_01", "date": "2026-11-10", "amt": "125000"},
                    {"id": "ORD_02", "date": "2026-11-11", "amt": "375000"},
                ]
            }
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        if self.path.startswith("/hook/out"):
            self.__class__.received_pings.append(
                {
                    "event": self.headers.get("X-ReconHub-Event"),
                    "sig": self.headers.get("X-ReconHub-Signature"),
                    "ts": self.headers.get("X-ReconHub-Timestamp"),
                    "body": body.decode("utf-8", errors="replace"),
                }
            )
            resp = b'{"received":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)
            return
        self.send_response(404)
        self.end_headers()


@pytest.fixture
def integrations_ui_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    invalidate_user_session_cache()
    invalidate_catalog_cache()
    clear_perm_cache()
    _MockIntegrationHttpHandler.received_pings = []

    db_file = tmp_path / "integrations_ui_test.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "test-secret-key-integrations-ui-99")
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)
    sync_from_code(engine)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    from tests.conftest import seed_perm_basics

    with engine.begin() as conn:
        u_admin = pk_from_insert(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="admin_ig",
                    FULL_NAME="Admin IG",
                    PASSWORD_HASH="hash",
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    CREATED_BY="sys",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        )
        u_owner = pk_from_insert(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="owner_ig",
                    FULL_NAME="Owner IG",
                    PASSWORD_HASH="hash",
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    CREATED_BY="sys",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        )
        u_op = pk_from_insert(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="operator_ig",
                    FULL_NAME="Operator IG",
                    PASSWORD_HASH="hash",
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    CREATED_BY="sys",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        )
        u_view = pk_from_insert(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="viewer_ig",
                    FULL_NAME="Viewer IG",
                    PASSWORD_HASH="hash",
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    CREATED_BY="sys",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        )
        seed_perm_basics(
            engine,
            {
                u_admin: ["ADMIN"],
                u_owner: ["TEMPLATE_OWNER"],
                u_op: ["OPERATOR"],
                u_view: ["VIEWER"],
            },
            conn=conn,
        )

    admin_ctx = Ctx(user_id=u_admin, username="admin_ig", full_name="Admin IG", roles=[Role.ADMIN])
    owner_ctx = Ctx(user_id=u_owner, username="owner_ig", full_name="Owner IG", roles=[Role.TEMPLATE_OWNER])
    op_ctx = Ctx(user_id=u_op, username="operator_ig", full_name="Operator IG", roles=[Role.OPERATOR])
    viewer_ctx = Ctx(user_id=u_view, username="viewer_ig", full_name="Viewer IG", roles=[Role.VIEWER])

    ds_res = create_dataset(
        admin_ctx,
        {
            "code": "SALES_IG",
            "name": "Doanh thu tích hợp",
            "default_write_mode": "APPEND",
            "business_keys": ["TXN_ID"],
            "partition_col": "TXN_DATE",
            "columns": [
                {
                    "col_name": "TXN_ID",
                    "label": "Mã GD",
                    "data_type": "STRING",
                    "is_required": True,
                    "is_business_key": True,
                },
                {"col_name": "TXN_DATE", "label": "Ngày GD", "data_type": "DATE", "is_required": True},
                {"col_name": "AMOUNT", "label": "Số tiền", "data_type": "NUMBER", "is_required": True},
            ],
        },
    )
    assert ds_res.ok and ds_res.data is not None

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _MockIntegrationHttpHandler)
    port = httpd.server_address[1]
    srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    srv_thread.start()

    try:
        yield {
            "engine": engine,
            "admin": admin_ctx,
            "owner": owner_ctx,
            "operator": op_ctx,
            "viewer": viewer_ctx,
            "dataset_id": int(ds_res.data["id"]),
            "mock_base_url": f"http://127.0.0.1:{port}",
            "pings": _MockIntegrationHttpHandler.received_pings,
        }
    finally:
        httpd.shutdown()
        httpd.server_close()
        engine.dispose()
        invalidate_catalog_cache()
        clear_perm_cache()


def test_integrations_page_permission_gate_and_admin_only_controls(
    integrations_ui_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm tra cổng phân quyền /integrations: None -> /login, OPERATOR & VIEWER -> /forbidden; TEMPLATE_OWNER bị khóa ALLOW_PRIVATE_NET & Outbound mutations; ADMIN mở đầy đủ."""
    import app.ui.pages.integrations as ig_page

    assert ig_page.MENU_CODE == "integrations"

    # 1. Chưa đăng nhập -> /login
    monkeypatch.setattr(ig_page, "get_current_ctx", lambda: None)
    anon_ui = ig_page.layout()
    redir_anon = _find_by_id(anon_ui, "ig-gate-redirect")
    assert redir_anon is not None and getattr(redir_anon, "href", None) == "/login"

    # 2. OPERATOR -> /forbidden
    monkeypatch.setattr(ig_page, "get_current_ctx", lambda: integrations_ui_env["operator"])
    op_ui = ig_page.layout()
    redir_op = _find_by_id(op_ui, "ig-gate-redirect")
    assert redir_op is not None and getattr(redir_op, "href", None) == "/forbidden"

    # 3. VIEWER -> /forbidden
    monkeypatch.setattr(ig_page, "get_current_ctx", lambda: integrations_ui_env["viewer"])
    vw_ui = ig_page.layout()
    redir_vw = _find_by_id(vw_ui, "ig-gate-redirect")
    assert redir_vw is not None and getattr(redir_vw, "href", None) == "/forbidden"

    # 4. TEMPLATE_OWNER -> vào được trang, tạo luồng được, nhưng ALLOW_PRIVATE_NET & Outbound Webhook bị disable
    monkeypatch.setattr(ig_page, "get_current_ctx", lambda: integrations_ui_env["owner"])
    owner_ui = ig_page.layout()
    assert _find_by_id(owner_ui, "ig-page-root") is not None
    assert getattr(_find_by_id(owner_ui, "ig-flow-save-btn"), "disabled", False) is False
    assert getattr(_find_by_id(owner_ui, "ig-conn-allow-private"), "disabled", False) is True
    assert getattr(_find_by_id(owner_ui, "ig-out-new-btn"), "disabled", False) is True
    assert getattr(_find_by_id(owner_ui, "ig-out-save-btn"), "disabled", False) is True
    assert getattr(_find_by_id(owner_ui, "ig-out-ping-btn"), "disabled", False) is True
    assert getattr(_find_by_id(owner_ui, "ig-out-rotate-btn"), "disabled", False) is True
    assert getattr(_find_by_id(owner_ui, "ig-out-delete-btn"), "disabled", False) is True
    assert getattr(_find_by_id(owner_ui, "ig-out-open-mapper-btn"), "disabled", False) is True

    # 5. ADMIN -> bật đầy đủ ALLOW_PRIVATE_NET & Outbound Webhook controls
    monkeypatch.setattr(ig_page, "get_current_ctx", lambda: integrations_ui_env["admin"])
    admin_ui = ig_page.layout()
    assert getattr(_find_by_id(admin_ui, "ig-conn-allow-private"), "disabled", True) is False
    assert getattr(_find_by_id(admin_ui, "ig-out-new-btn"), "disabled", True) is False
    assert getattr(_find_by_id(admin_ui, "ig-out-save-btn"), "disabled", True) is False
    assert getattr(_find_by_id(admin_ui, "ig-out-open-mapper-btn"), "disabled", True) is False
    assert _find_by_id(admin_ui, "wpm-modal") is not None
    assert _find_by_id(admin_ui, "wpm-modal-root") is not None

    # 6. Không còn banner alert nội tuyến trên trang; dùng NotificationContainer + Modal JSON + cURL cố định dòng
    for removed_id in (
        "ig-flow-alert",
        "ig-conn-alert",
        "ig-in-alert",
        "ig-out-alert",
        "ig-conn-test-result-slot",
        "ig-out-ping-result-slot",
    ):
        assert _find_by_id(admin_ui, removed_id) is None
    assert _find_by_id(admin_ui, "ig-toast-slot") is not None
    assert _find_by_id(admin_ui, "ig-json-modal") is not None
    assert _find_by_id(admin_ui, "ig-conn-inspect-json-btn") is not None
    assert _find_by_id(admin_ui, "ig-flow-inspect-json-btn") is not None
    assert _find_by_id(admin_ui, "ig-conn-panel-session") is not None
    conn_curl = _find_by_id(admin_ui, "ig-conn-curl-input")
    flow_curl = _find_by_id(admin_ui, "ig-flow-curl-input")
    assert getattr(conn_curl, "minRows", None) == 4 and getattr(conn_curl, "maxRows", None) == 4
    assert getattr(flow_curl, "minRows", None) == 3 and getattr(flow_curl, "maxRows", None) == 3

    # 7. Regression guards cho UI-007 (label sạch), UI-008 (.rh-inline-switch-cell), UI-009 (Tabulator + 4 sub-tabs)
    assert getattr(_find_by_id(admin_ui, "ig-flow-form-title"), "children", None) == ""
    next_cur_inp = _find_by_id(admin_ui, "ig-flow-next-cursor-path")
    assert "has_next" not in str(getattr(next_cur_inp, "label", ""))
    for n in _walk_nodes(admin_ui):
        lbl = getattr(n, "label", None)
        if isinstance(lbl, str):
            assert "has_next" not in lbl
            assert "(CODE)" not in lbl
            assert "(WRITE_MODE)" not in lbl

    inline_switch_cells = [
        n for n in _walk_nodes(admin_ui) if "rh-inline-switch-cell" in str(getattr(n, "className", ""))
    ]
    assert len(inline_switch_cells) >= 5

    main_tabs = _find_by_id(admin_ui, "ig-main-tabs")
    assert main_tabs is not None
    main_tab_vals = [
        getattr(n, "value", None)
        for n in getattr(main_tabs.children[0], "children", [])
        if type(n).__name__ == "TabsTab"
    ]
    assert main_tab_vals == ["flows", "jobs", "connectors", "inbound", "outbound"]
    assert _find_by_id(admin_ui, "ig-jobs-tabulator") is not None
    assert _find_by_id(admin_ui, "ig-jobs-kill-orphans-btn") is not None
    assert _find_by_id(admin_ui, "ig-jobs-refresh-btn") is not None

    # Đã bỏ phần Chi tiết lô #... và hộp JSON Body truyền vào dư thừa trên vùng chi tiết Lịch sử thực thi
    for removed_detail_id in (
        "ig-exec-detail-header",
        "ig-exec-body-pre",
        "ig-exec-copy-body-btn",
        "ig-exec-body-copy-done",
    ):
        assert _find_by_id(admin_ui, removed_detail_id) is None

    subtabs = _find_by_id(admin_ui, "ig-flow-subtabs")
    assert subtabs is not None
    subtab_vals = [getattr(n, "value", None) for n in _walk_nodes(subtabs) if type(n).__name__ == "TabsTab"]
    assert subtab_vals == ["config", "dataset", "history", "dryrun"]

    assert _find_by_id(admin_ui, "ig-flow-page-size") is None
    assert getattr(_find_by_id(admin_ui, "ig-flow-max-retries"), "value", None) == "5"
    assert getattr(_find_by_id(admin_ui, "ig-flow-concurrency"), "value", None) == "5"
    assert _find_by_id(admin_ui, "ig-flow-progress-wrap") is not None
    for store_id in (
        "ig-dryrun-grid-store",
        "ig-dataset-grid-store",
        "ig-execs-grid-store",
        "ig-reqlogs-grid-store",
        "ig-inbox-grid-store",
        "ig-outbox-grid-store",
        "ig-jobs-grid-store",
    ):
        assert _find_by_id(admin_ui, store_id) is not None

    js_text = Path("app/ui/assets/integrations_tabulator.js").read_text(encoding="utf-8")
    assert "Xem chi tiết" not in js_text
    assert 'data-ig-action="kill_job"' in js_text
    assert "Dừng (Kill)" in js_text


def test_integrations_four_states_render_helpers() -> None:
    """Kiểm tra đủ 4 trạng thái (loading, empty, error kèm Thử lại, data) và che giấu secret trên các danh sách."""
    from app.ui.pages.integrations import (
        render_connector_master_list,
        render_flow_executions_table,
        render_flow_master_list,
        render_inbound_inbox_table,
        render_inbound_master_list,
        render_outbound_master_list,
        render_outbound_outbox_table,
    )

    assert render_flow_master_list(None, loading=True) is not None
    assert "Chưa có luồng tích hợp" in str(render_flow_master_list([]))
    err_flow = render_flow_master_list(
        [{"id": 1, "code": "F1", "name": "Flow 1", "source_type": "REST_API", "write_mode": "UPSERT"}],
        error="Mất kết nối DB",
    )
    assert "Mất kết nối DB" in str(err_flow) and "F1" in str(err_flow)

    conn_ui = render_connector_master_list(
        [
            {
                "id": 2,
                "code": "ERP_API",
                "name": "ERP",
                "base_url": "https://erp.example.com",
                "auth_type": "BEARER",
                "has_auth_secret": True,
                "allow_private_net": False,
                "is_active": True,
            }
        ]
    )
    assert "Đã cấu hình" in str(conn_ui)

    assert render_flow_executions_table(None, loading=True) is not None
    assert "Chưa có lịch sử" in str(render_flow_executions_table([]))

    assert render_inbound_master_list(None, loading=True) is not None
    assert render_inbound_inbox_table(None, loading=True) is not None
    assert render_outbound_master_list(None, loading=True) is not None
    assert render_outbound_outbox_table(None, loading=True) is not None


def test_integrations_all_four_tabs_actions_end_to_end(
    integrations_ui_env: dict[str, Any],
) -> None:
    """Kiểm thử toàn diện cả 4 Tab qua helper nghiệp vụ UI: Connector -> Flow (per-source WRITE_MODE, Dry-run, Run now) -> Inbound Webhook (one-time secret, rotate, replay) -> Outbound Webhook (create, ping, rotate, retry, delete)."""
    import app.ui.pages.integrations as ig_page

    admin: Ctx = integrations_ui_env["admin"]
    owner: Ctx = integrations_ui_env["owner"]
    engine = integrations_ui_env["engine"]
    ds_id: int = integrations_ui_env["dataset_id"]
    mock_base: str = integrations_ui_env["mock_base_url"]

    # --- TAB 2: Kết nối REST API ---
    # TEMPLATE_OWNER không được bật allow_private_net=True
    bad_conn_id, bad_conn_err, _ = ig_page.submit_connector_form(
        owner,
        connector_id=None,
        code="CONN_DENIED",
        name="Denied Private",
        base_url=mock_base,
        auth_type="NONE",
        auth_location="HEADER",
        auth_key_name=None,
        auth_secret_val=None,
        auth_username=None,
        auth_token_url=None,
        auth_client_id=None,
        timeout_sec=15,
        verify_ssl=True,
        allow_private_net=True,
        is_active=True,
        row_version=None,
    )
    assert bad_conn_id is None and bad_conn_err is not None

    # ADMIN tạo kết nối API BEARER với allow_private_net=True trỏ vào mock HTTP server
    conn_id, conn_err, conn_data = ig_page.submit_connector_form(
        admin,
        connector_id=None,
        code="MOCK_ERP",
        name="Mock ERP Server",
        base_url=mock_base,
        auth_type="BEARER",
        auth_location="HEADER",
        auth_key_name=None,
        auth_secret_val="super-secret-bearer-token-123",
        auth_username=None,
        auth_token_url=None,
        auth_client_id=None,
        timeout_sec=15,
        verify_ssl=True,
        allow_private_net=True,
        is_active=True,
        row_version=None,
    )
    assert conn_err is None and conn_id is not None and conn_data is not None
    assert conn_data["has_auth_secret"] is True
    assert "super-secret-bearer-token-123" not in json.dumps(conn_data)

    # Kiểm tra kết nối API trực tiếp
    probe_ui, probe_err = ig_page.run_connector_test_action(admin, conn_id, "/api/sales")
    assert probe_err is None and "200" in str(probe_ui)

    # --- TAB 1: Luồng tích hợp (per-source WRITE_MODE = UPSERT, Dry-run 20 dòng & Chạy ngay) ---
    mapping_json_str = json.dumps(
        [
            {"source": "$.id", "target": "TXN_ID"},
            {"source": "$.date", "target": "TXN_DATE"},
            {"source": "$.amt", "target": "AMOUNT"},
        ]
    )
    flow_id, flow_err, flow_data = ig_page.submit_flow_form(
        admin,
        flow_id=None,
        code="FLOW_ERP_UPSERT",
        name="Kéo đơn hàng ERP theo UPSERT",
        source_type="REST_API",
        api_connector_id=conn_id,
        target_dataset_id=ds_id,
        write_mode="UPSERT",
        dedup_policy="LAST_WINS",
        range_mode="PAYLOAD_MIN_MAX",
        endpoint_path="/api/sales",
        http_method="GET",
        records_json_path="$.items",
        pagination_mode="NONE",
        mapping_json_text=mapping_json_str,
        schedule_enabled=True,
        cron_expr="*/15 * * * *",
        post_action_type="NONE",
        post_template_id=None,
        post_batch_id=None,
        is_active=True,
        row_version=None,
    )
    assert flow_err is None and flow_id is not None and flow_data is not None
    assert str(flow_data["write_mode"]) == "UPSERT"

    # Dry-run 20 dòng không ghi DB
    dry_ui, dry_err = ig_page.run_flow_dryrun_action(admin, flow_id)
    assert dry_err is None and "ORD_01" in str(dry_ui)
    samp_before = query_dataset_sample(admin, ds_id)
    assert samp_before.ok and samp_before.data is not None and samp_before.data["total_rows"] == 0

    # Chạy ngay -> nạp 2 dòng vào RECON_DS_SALES_IG và ghi lịch sử thực thi
    run_res, run_err = ig_page.run_flow_now_action(admin, flow_id)
    assert run_err is None and run_res is not None
    samp_after = query_dataset_sample(admin, ds_id)
    assert samp_after.ok and samp_after.data is not None and samp_after.data["total_rows"] == 2

    # Kiểm chứng cập nhật luồng qua submit_flow_form bảo toàn nguyên vẹn các khóa lồng nhau của source_config & post_action_config
    from app.services.integration_flow import update_integration_flow

    seeded_upd = update_integration_flow(
        admin,
        flow_id,
        {
            "source_config": {
                "endpoint_path": "/api/sales",
                "method": "GET",
                "records_json_path": "$.items",
                "pagination_mode": "PAGE",
                "page_size": 250,
                "max_pages": 12,
                "query_params": {"channel": "POS"},
            },
            "post_action_type": "TRIGGER_TEMPLATE_RUN",
            "post_action_config": {
                "template_id": 77,
                "window_days": 7,
                "range_source": "FLOW_WINDOW",
            },
        },
    )
    assert seeded_upd.ok and seeded_upd.data is not None
    upd_fid, upd_ferr, upd_fdata = ig_page.submit_flow_form(
        admin,
        flow_id=flow_id,
        code="FLOW_ERP_UPSERT",
        name="Kéo đơn hàng ERP theo UPSERT (đã sửa tên)",
        source_type="REST_API",
        api_connector_id=conn_id,
        target_dataset_id=ds_id,
        write_mode="UPSERT",
        dedup_policy="LAST_WINS",
        range_mode="PAYLOAD_MIN_MAX",
        endpoint_path="/api/sales",
        http_method="GET",
        records_json_path="$.items",
        pagination_mode="PAGE",
        mapping_json_text=mapping_json_str,
        schedule_enabled=True,
        cron_expr="*/15 * * * *",
        post_action_type="TRIGGER_TEMPLATE_RUN",
        post_template_id=88,
        post_batch_id=None,
        is_active=True,
        row_version=int(seeded_upd.data["row_version"]),
    )
    assert upd_ferr is None and upd_fid == flow_id and upd_fdata is not None
    assert upd_fdata["source_config"]["page_size"] == 250
    assert upd_fdata["source_config"]["max_pages"] == 12
    assert upd_fdata["source_config"]["query_params"] == {"channel": "POS"}
    assert upd_fdata["post_action_config"]["template_id"] == 88
    assert upd_fdata["post_action_config"]["window_days"] == 7
    assert upd_fdata["post_action_config"]["range_source"] == "FLOW_WINDOW"

    # Tạo thêm Luồng thứ 2 nguồn WEBHOOK ghi vào CÙNG Dataset ở chế độ APPEND
    wh_flow_id, wh_flow_err, _ = ig_page.submit_flow_form(
        owner,
        flow_id=None,
        code="FLOW_WH_APPEND",
        name="Nhận sự kiện Webhook theo APPEND",
        source_type="WEBHOOK",
        api_connector_id=None,
        target_dataset_id=ds_id,
        write_mode="APPEND",
        dedup_policy="LAST_WINS",
        range_mode="PAYLOAD_MIN_MAX",
        endpoint_path="/",
        http_method="POST",
        records_json_path="$.records",
        pagination_mode="NONE",
        mapping_json_text=mapping_json_str,
        schedule_enabled=False,
        cron_expr=None,
        post_action_type="NONE",
        post_template_id=None,
        post_batch_id=None,
        is_active=True,
        row_version=None,
    )
    assert wh_flow_err is None and wh_flow_id is not None

    # --- TAB 3: Inbound Webhooks ---
    ep_id, ep_err, ep_data, one_time_in_secret = ig_page.submit_inbound_endpoint_form(
        owner,
        endpoint_id=None,
        code="PARTNER_SALES_HOOK",
        name="Cổng nhận đơn hàng đối tác",
        flow_id=wh_flow_id,
        auth_mode="HMAC_SHA256",
        signature_header="X-Webhook-Signature",
        timestamp_header="X-Webhook-Timestamp",
        max_payload_bytes=1048576,
        custom_secret=None,
        is_active=True,
        row_version=None,
    )
    assert ep_err is None and ep_id is not None and ep_data is not None
    assert ep_data["webhook_path"] == "/api/v1/webhooks/PARTNER_SALES_HOOK"
    assert one_time_in_secret is not None and len(one_time_in_secret) >= 16

    # Xoay khóa Secret -> nhận khóa mới 1 lần
    rot_in_secret, rot_in_err = ig_page.rotate_inbound_secret_action(owner, ep_id)
    assert rot_in_err is None and rot_in_secret is not None and rot_in_secret != one_time_in_secret

    # Gửi 1 bản tin lỗi JSONPath/kiểu dữ liệu để vào trạng thái FAILED rồi bấm Phát lại (Replay)
    bad_wh_body = json.dumps({"records": [{"id": "ORD_BAD", "date": "2026-11-12", "amt": "BAD_DEC"}]}).encode("utf-8")
    now_ts = int(datetime.now(timezone.utc).timestamp())
    sig = sign_webhook_payload(rot_in_secret, now_ts, bad_wh_body)
    code_http, recv_data = receive_inbound_webhook(
        "PARTNER_SALES_HOOK",
        bad_wh_body,
        {
            "X-Webhook-Signature": sig,
            "X-Webhook-Timestamp": str(now_ts),
            "Idempotency-Key": "evt-bad-1",
        },
        now_ts=now_ts,
        engine=engine,
    )
    assert code_http == 202 and recv_data["inbox_id"] > 0
    process_pending_webhook_inbox(engine=engine)
    inbox_id = int(recv_data["inbox_id"])

    # Sửa payload mẫu trong DB hoặc kiểm chứng replay chuyển FAILED -> PENDING
    ok_rep, msg_rep = ig_page.replay_inbox_action(owner, inbox_id)
    assert ok_rep is True and "PENDING" in msg_rep
    with engine.connect() as conn:
        st_after = (
            conn.execute(recon_webhook_inbox.select().where(recon_webhook_inbox.c.ID == inbox_id))
            .mappings()
            .one()["STATUS"]
        )
    assert st_after == "PENDING"

    # --- TAB 4: Outbound Webhooks (ADMIN only) ---
    # TEMPLATE_OWNER bị từ chối tạo Outbound Subscription
    denied_sub_id, denied_sub_err, _, _ = ig_page.submit_outbound_sub_form(
        owner,
        sub_id=None,
        code="SUB_DENIED",
        name="Denied Outbound",
        target_url=f"{mock_base}/hook/out",
        events=["RECON_RUN_COMPLETED"],
        timeout_sec=10,
        max_retries=3,
        filter_template_id=None,
        filter_dataset_id=None,
        custom_secret=None,
        allow_private_net=True,
        is_active=True,
        row_version=None,
    )
    assert denied_sub_id is None and denied_sub_err is not None

    # ADMIN tạo Outbound Subscription thành công, nhận plain_secret 1 lần
    sub_id, sub_err, sub_data, out_secret = ig_page.submit_outbound_sub_form(
        admin,
        sub_id=None,
        code="SUB_FINANCE_NOTIFY",
        name="Thông báo kế toán",
        target_url=f"{mock_base}/hook/out",
        events=["RECON_RUN_COMPLETED", "INGEST_COMPLETED"],
        timeout_sec=10,
        max_retries=5,
        filter_template_id=None,
        filter_dataset_id=ds_id,
        custom_secret=None,
        allow_private_net=True,
        is_active=True,
        row_version=None,
    )
    assert sub_err is None and sub_id is not None and sub_data is not None
    assert out_secret is not None and len(out_secret) >= 16

    # Ping thử -> HTTP 200 kèm chữ ký X-ReconHub-Signature tại mock server
    ping_ui, ping_err = ig_page.ping_outbound_sub_action(admin, sub_id)
    assert ping_err is None and "200" in str(ping_ui)
    assert len(integrations_ui_env["pings"]) == 1
    assert integrations_ui_env["pings"][0]["event"] == "WEBHOOK_PING"
    assert str(integrations_ui_env["pings"][0]["sig"]).startswith("sha256=")

    # Xoay khóa Outbound Secret
    new_out_secret, rot_out_err = ig_page.rotate_outbound_secret_action(admin, sub_id)
    assert rot_out_err is None and new_out_secret is not None and new_out_secret != out_secret

    # Tạo 1 bản tin Outbox DEAD_LETTER rồi bấm Gửi lại (retry_outbox_item)
    enq_cnt = emit_outbound_event(
        "INGEST_COMPLETED",
        "batch-99",
        {"batch_id": 99},
        dataset_id=ds_id,
        engine=engine,
    )
    assert enq_cnt == 1
    with engine.begin() as conn:
        ob_row = conn.execute(recon_webhook_outbox.select()).mappings().first()
        assert ob_row is not None
        ob_id = int(ob_row["ID"])
        conn.execute(
            recon_webhook_outbox.update()
            .where(recon_webhook_outbox.c.ID == ob_id)
            .values(STATUS="DEAD_LETTER", ATTEMPT_COUNT=5, LAST_HTTP_STATUS=503)
        )

    ok_retry, retry_msg = ig_page.retry_outbox_action(admin, ob_id)
    assert ok_retry is True and "PENDING" in retry_msg

    # Xóa đăng ký Outbound
    ok_del, _ = ig_page.delete_outbound_sub_action(admin, sub_id)
    assert ok_del is True

    # --- Cloud UX: Tách cURL + Khám phá API & Tự tạo Dataset đích ---
    disc_data, _, disc_err = ig_page.run_flow_discover_action(
        admin,
        api_connector_id=1,
        target_dataset_id=None,
        flow_code="FLOW_AUTO_CLOUD",
        flow_name="Tự động khám phá đơn hàng",
        write_mode="APPEND",
        endpoint_path="/api/sales",
        http_method="GET",
        records_json_path="AUTO",
        pagination_mode="NONE",
    )
    assert disc_err is None and disc_data is not None
    assert disc_data["created_new_dataset"] is True
    assert disc_data["discovered_records_path"] == "$.items"
    assert disc_data["valid_rows"] == 2

    # --- WEBHOOK: Bấm "Khám phá & Tự tạo Dataset" khi không chọn Kết nối REST API ---
    wh_disc, _, wh_disc_err = ig_page.run_flow_discover_action(
        owner,
        source_type="WEBHOOK",
        api_connector_id=None,
        target_dataset_id=None,
        flow_code="FLOW_ERP_INBOUND",
        flow_name="test inbound webhook",
        write_mode="APPEND",
        endpoint_path="/",
        http_method="POST",
        records_json_path="AUTO",
        pagination_mode="NONE",
        mapping_json_text='[{"source": "$.doc_no", "target": "DOC_NO"}, {"source": "$.amount", "target": "AMOUNT"}]',
    )
    assert wh_disc_err is None and wh_disc is not None
    assert wh_disc["created_new_dataset"] is True
    assert wh_disc["columns"] == ["DOC_NO", "AMOUNT"]

    # --- SESSION_TOKEN + Header dấu chấm (Abp.TenantId) + thông báo lỗi chi tiết theo trường ---
    sess_id, sess_err, sess_data = ig_page.submit_connector_form(
        owner,
        connector_id=None,
        code="CMMS_SESSION_UI",
        name="CMMS Session UI",
        base_url="https://93.184.216.34",
        auth_type="SESSION_TOKEN",
        auth_location="HEADER",
        auth_key_name=None,
        auth_secret_val=None,
        auth_username=None,
        auth_token_url=None,
        auth_client_id=None,
        timeout_sec=30,
        verify_ssl=True,
        allow_private_net=False,
        is_active=True,
        default_headers_text='{"Abp.TenantId": "2"}',
        login_url="https://93.184.216.34/api/TokenAuth/Authenticate",
        login_method="POST",
        login_content_type="JSON",
        login_body='{"userNameOrEmailAddress": "demo", "password": "synthetic_ui_pw"}',
        token_extract_path="AUTO",
        session_location="HEADER",
        session_header_name="Authorization",
        token_prefix="Bearer ",
    )
    assert sess_err is None and sess_id is not None and sess_data is not None
    assert sess_data["default_headers"] == {"Abp.TenantId": "2"}

    # Gửi thiếu login_url cho SESSION_TOKEN -> báo lỗi rõ tên trường thay vì chỉ "Dữ liệu không hợp lệ"
    bad_sess_id, bad_sess_err, _ = ig_page.submit_connector_form(
        owner,
        connector_id=None,
        code="BAD_SESSION_UI",
        name="Bad Session",
        base_url="https://93.184.216.34",
        auth_type="SESSION_TOKEN",
        auth_location="HEADER",
        auth_key_name=None,
        auth_secret_val=None,
        auth_username=None,
        auth_token_url=None,
        auth_client_id=None,
        timeout_sec=30,
        login_url="",
        login_body="",
    )
    assert bad_sess_id is None and bad_sess_err is not None
    assert "SESSION_TOKEN" in bad_sess_err or "login_url" in bad_sess_err


def test_outbound_universal_event_catalog_filters_preview_and_ui_guards(
    integrations_ui_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm chứng Bước 4 Task 125 trên /integrations:
    - Guard UI-007 (nhãn sạch 1 dòng, không VD:/{{ /hằng số kỹ thuật/!) & UI-008 (.rh-inline-switch-cell).
    - Nạp danh mục sự kiện gom nhóm từ list_available_webhook_events (kèm tự phát hiện Audit mới + extra_events không trùng).
    - Lưu & nạp lại bộ lọc report_id và field_equals; bắt lỗi cú pháp field_equals thân thiện.
    - Mở Modal Xem trước JSON & đổi sự kiện mẫu REPORT_EXPORT_READY <-> AUDIT.USER.CREATE_USER cập nhật JSON + variable_hints.
    """
    from types import SimpleNamespace

    import app.ui.pages.integrations as ig_page
    from app.core.audit import write_audit_log
    from app.db.metadata import recon_report
    from app.schemas.errors import ServiceResult

    admin: Ctx = integrations_ui_env["admin"]
    engine = integrations_ui_env["engine"]
    mock_base: str = integrations_ui_env["mock_base_url"]
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    # Seed 1 báo cáo và 1 sự kiện Audit mới trong RECON_AUDIT_LOG
    with engine.begin() as conn:
        rpt_id = pk_from_insert(
            conn.execute(
                recon_report.insert().values(
                    CODE="RPT_FIN_DAILY",
                    NAME="Báo cáo doanh thu ngày",
                    OWNER="admin_ig",
                    DEFAULT_FAVORITE="N",
                    IS_VISIBLE="Y",
                    IS_ACTIVE="Y",
                    CREATED_BY="admin_ig",
                    CREATED_AT=now,
                    UPDATED_BY="admin_ig",
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
        )
        write_audit_log(
            conn,
            "RECON_CUSTOM_BILLING",
            99,
            "APPROVE_INVOICE",
            "admin_ig",
            new_data={"status": "APPROVED"},
            now=now,
        )

    monkeypatch.setattr(ig_page, "get_current_ctx", lambda: admin)
    admin_ui = ig_page.layout()

    # 1. Kiểm tra ig-out-events gom nhóm + searchable/clearable + tự phát hiện sự kiện Audit mới
    ev_sel = _find_by_id(admin_ui, "ig-out-events")
    assert ev_sel is not None
    assert getattr(ev_sel, "searchable", False) is True
    assert getattr(ev_sel, "clearable", False) is True
    ev_data = getattr(ev_sel, "data", None)
    assert isinstance(ev_data, list) and len(ev_data) >= 2
    assert all(isinstance(g, dict) and "group" in g and "items" in g for g in ev_data)
    all_ev_values = [item["value"] for g in ev_data for item in g["items"]]
    assert len(all_ev_values) == len(set(all_ev_values))  # không trùng value
    assert "REPORT_EXPORT_READY" in all_ev_values
    assert "BATCH_RUN_COMPLETED" in all_ev_values
    assert "AUDIT.*" in all_ev_values
    assert "AUDIT.RECON_CUSTOM_BILLING.APPROVE_INVOICE" in all_ev_values

    # Fallback khi service lỗi + bổ sung extra_events tùy chỉnh không trùng lặp
    monkeypatch.setattr(
        ig_page,
        "list_available_webhook_events",
        lambda _ctx: ServiceResult.fail("DB_ERR", "Lỗi thử nghiệm"),
    )
    fallback_catalog = ig_page._load_outbound_event_catalog(
        admin,
        extra_events=["AUDIT.LEGACY_MOD.SYNC_DATA", "RECON_RUN_COMPLETED"],
    )
    fb_vals = [item["value"] for g in fallback_catalog for item in g["items"]]
    assert len(fb_vals) == len(set(fb_vals))
    assert "AUDIT.LEGACY_MOD.SYNC_DATA" in fb_vals
    assert "REPORT_EXPORT_READY" in fb_vals
    monkeypatch.undo()
    monkeypatch.setattr(ig_page, "get_current_ctx", lambda: admin)

    # 2. Kiểm tra Lọc theo báo cáo nạp từ list_reports và Guard UI-007 & UI-008 trên Tab Outbound
    rpt_sel = _find_by_id(admin_ui, "ig-out-filter-report")
    assert rpt_sel is not None
    assert getattr(rpt_sel, "searchable", False) is True
    assert getattr(rpt_sel, "clearable", False) is True
    rpt_vals = [opt["value"] for opt in (getattr(rpt_sel, "data", None) or [])]
    assert str(rpt_id) in rpt_vals

    fe_inp = _find_by_id(admin_ui, "ig-out-filter-field-equals")
    assert fe_inp is not None
    assert getattr(fe_inp, "label", None) == "Điều kiện lọc dữ liệu"
    assert "new_data.status=DONE" in str(getattr(fe_inp, "placeholder", ""))

    # Guard UI-007 trên toàn bộ Tab Outbound
    out_tab = next(
        n for n in _walk_nodes(admin_ui) if type(n).__name__ == "TabsPanel" and getattr(n, "value", None) == "outbound"
    )
    for node in _walk_nodes(out_tab):
        lbl = getattr(node, "label", None)
        if isinstance(lbl, str):
            assert "VD:" not in lbl
            assert "{{" not in lbl
            assert "field_equals" not in lbl
            assert "new_data" not in lbl
            assert "(CODE)" not in lbl
            assert "!" not in lbl

    # Guard UI-008: cả 2 Switch trong Tab Outbound đều bọc trực tiếp trong .rh-inline-switch-cell
    out_switch_cells = [
        n for n in _walk_nodes(out_tab) if "rh-inline-switch-cell" in str(getattr(n, "className", ""))
    ]
    wrapped_switch_ids = {
        getattr(child, "id", None)
        for cell in out_switch_cells
        for child in _walk_nodes(cell)
        if type(child).__name__ == "Switch"
    }
    assert {"ig-out-allow-private", "ig-out-is-active"}.issubset(wrapped_switch_ids)

    # Nút Xem thử JSON và nút Thiết kế kéo thả JSON (bên trong ig-out-row-payload-tpl) đều có whiteSpace: nowrap
    preview_btn = _find_by_id(out_tab, "ig-out-preview-payload-btn")
    assert preview_btn is not None
    assert (getattr(preview_btn, "style", None) or {}).get("whiteSpace") == "nowrap"

    tpl_row = _find_by_id(out_tab, "ig-out-row-payload-tpl")
    assert tpl_row is not None
    mapper_btn = _find_by_id(tpl_row, "ig-out-open-mapper-btn")
    assert mapper_btn is not None
    assert (getattr(mapper_btn, "style", None) or {}).get("whiteSpace") == "nowrap"
    assert _find_by_id(tpl_row, "ig-out-payload-template") is not None

    # 3. Lưu & nạp lại report_id và field_equals; bắt lỗi cú pháp field_equals thân thiện
    bad_id, bad_err, _, _ = ig_page.submit_outbound_sub_form(
        admin,
        sub_id=None,
        code="SUB_BAD_FE",
        name="Lỗi lọc dữ liệu",
        target_url=f"{mock_base}/hook/out",
        events=["AUDIT.*"],
        timeout_sec=10,
        max_retries=3,
        filter_template_id=None,
        filter_dataset_id=None,
        filter_report_id=str(rpt_id),
        filter_field_equals_text="khong_co_dau_bang",
        custom_secret=None,
        allow_private_net=True,
        is_active=True,
    )
    assert bad_id is None and bad_err is not None and "=" in bad_err

    saved_id, saved_err, saved_data, _ = ig_page.submit_outbound_sub_form(
        admin,
        sub_id=None,
        code="SUB_RPT_FILTER",
        name="Theo dõi xuất báo cáo hoàn tất",
        target_url=f"{mock_base}/hook/out",
        events=["REPORT_EXPORT_READY", "AUDIT.RECON_RPT_EXPORT.EXECUTE_EXPORT", "AUDIT.LEGACY_MOD.CUSTOM_ACT"],
        timeout_sec=10,
        max_retries=5,
        filter_template_id=None,
        filter_dataset_id=None,
        filter_report_id=str(rpt_id),
        filter_field_equals_text="new_data.status=DONE, action=EXECUTE_EXPORT",
        custom_secret=None,
        allow_private_net=True,
        is_active=True,
    )
    assert saved_err is None and saved_id is not None and saved_data is not None
    assert saved_data["event_filter"] == {
        "report_id": rpt_id,
        "field_equals": {"new_data.status": "DONE", "action": "EXECUTE_EXPORT"},
    }

    # Nạp lại qua callback handle_outbound_select_or_new
    monkeypatch.setattr(
        ig_page.dash,
        "callback_context",
        SimpleNamespace(
            triggered=[{"prop_id": "btn.n_clicks", "value": 1}],
            triggered_id={"type": "ig-out-item-btn", "id": saved_id},
        ),
    )
    sel_out = ig_page.handle_outbound_select_or_new(None, [1], 1)
    assert len(sel_out) == 30
    reloaded_ev_catalog = sel_out[7]
    reloaded_ev_vals = [item["value"] for g in reloaded_ev_catalog for item in g["items"]]
    assert "AUDIT.LEGACY_MOD.CUSTOM_ACT" in reloaded_ev_vals
    assert len(reloaded_ev_vals) == len(set(reloaded_ev_vals))
    assert sel_out[8] == ["REPORT_EXPORT_READY", "AUDIT.RECON_RPT_EXPORT.EXECUTE_EXPORT", "AUDIT.LEGACY_MOD.CUSTOM_ACT"]
    assert sel_out[11] == str(rpt_id)
    assert sel_out[12] == "new_data.status=DONE, action=EXECUTE_EXPORT"

    # Xóa sạch toàn bộ bộ lọc -> event_filter trở về None
    upd_id, upd_err, upd_data, _ = ig_page.submit_outbound_sub_form(
        admin,
        sub_id=saved_id,
        code="SUB_RPT_FILTER",
        name="Theo dõi xuất báo cáo hoàn tất",
        target_url=f"{mock_base}/hook/out",
        events=["REPORT_EXPORT_READY"],
        timeout_sec=10,
        max_retries=5,
        filter_template_id="",
        filter_dataset_id="",
        filter_report_id=None,
        filter_field_equals_text="",
        custom_secret=None,
        allow_private_net=True,
        is_active=True,
        row_version=int(saved_data["row_version"]),
    )
    assert upd_err is None and upd_id == saved_id and upd_data is not None
    assert upd_data["event_filter"] is None

    # 4. Mở Modal Xem trước JSON cho REPORT_EXPORT_READY & đổi sang AUDIT.USER.CREATE_USER
    opened, modal_title, modal_ui, toast_out = ig_page.handle_outbound_payload_preview(
        1,
        "STANDARD",
        None,
        ["REPORT_EXPORT_READY"],
    )
    assert opened is True
    assert modal_title == "Xem trước nội dung JSON Outbound Webhook"
    assert toast_out is ig_page.dash.no_update

    ev_picker = _find_by_id(modal_ui, "ig-out-preview-event-select")
    assert ev_picker is not None
    assert getattr(ev_picker, "value", None) == "REPORT_EXPORT_READY"
    picker_vals = {opt["value"] for opt in (getattr(ev_picker, "data", None) or [])}
    assert {"REPORT_EXPORT_READY", "AUDIT.USER.CREATE_USER", "AUDIT.*"}.issubset(picker_vals)

    pre_rpt = _find_by_id(modal_ui, "ig-json-modal-pre")
    hints_rpt = _find_by_id(modal_ui, "ig-out-preview-hints")
    assert pre_rpt is not None and "REPORT_EXPORT_READY" in str(pre_rpt.children)
    assert "download_path" in str(pre_rpt.children)
    assert hints_rpt is not None and "{{data.export_id}}" in str(hints_rpt.children)
    assert "{{data.download_path}}" in str(hints_rpt.children)

    # Đổi sự kiện mẫu ngay trong Modal -> AUDIT.USER.CREATE_USER
    audit_body, audit_toast = ig_page.handle_outbound_preview_event_change(
        "AUDIT.USER.CREATE_USER",
        "STANDARD",
        None,
    )
    assert audit_toast is ig_page.dash.no_update
    pre_audit = _find_by_id(audit_body, "ig-json-modal-pre")
    hints_audit = _find_by_id(audit_body, "ig-out-preview-hints")
    assert pre_audit is not None and "AUDIT.USER.CREATE_USER" in str(pre_audit.children)
    assert "old_data" in str(pre_audit.children) and "new_data" in str(pre_audit.children)
    assert hints_audit is not None and "{{data.entity}}" in str(hints_audit.children)
    assert "{{data.new_data}}" in str(hints_audit.children)
    assert "{{data.export_id}}" not in str(hints_audit.children)

    # Kiểm tra chế độ TEAMS_CARD với AUDIT.USER.CREATE_USER
    teams_body, teams_toast = ig_page.handle_outbound_preview_event_change(
        "AUDIT.USER.CREATE_USER",
        "TEAMS_CARD",
        None,
    )
    assert teams_toast is ig_page.dash.no_update
    pre_teams = _find_by_id(teams_body, "ig-json-modal-pre")
    assert pre_teams is not None and "MessageCard" in str(pre_teams.children)
    assert "CREATE_USER" in str(pre_teams.children)


def test_refresh_all_integration_lists_skips_event_catalog_on_non_global_triggers(
    integrations_ui_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Finding #6 & #7:
    - Không còn hằng chết OUTBOUND_EVENT_OPTIONS.
    - Trigger tìm kiếm Flow (ig-flow-search) hoặc ig-refresh-seq KHÔNG quét lại danh mục sự kiện/báo cáo
      và trả dash.no_update cho ig-out-filter-report.data (index 15) & ig-out-events.data (index 16).
    - Trigger ig-global-refresh-btn (hoặc ig-retry-btn / gọi trực tiếp không có callback_context) nạp lại bình thường.
    """
    from types import SimpleNamespace

    import app.ui.pages.integrations as ig_page

    assert not hasattr(ig_page, "OUTBOUND_EVENT_OPTIONS")

    admin: Ctx = integrations_ui_env["admin"]
    monkeypatch.setattr(ig_page, "get_current_ctx", lambda: admin)

    orig_list_events = ig_page.list_available_webhook_events
    orig_list_reports = ig_page.list_reports
    event_calls = 0
    report_calls = 0

    def _spy_list_events(ctx: Ctx) -> Any:
        nonlocal event_calls
        event_calls += 1
        return orig_list_events(ctx)

    def _spy_list_reports(ctx: Ctx) -> Any:
        nonlocal report_calls
        report_calls += 1
        return orig_list_reports(ctx)

    monkeypatch.setattr(ig_page, "list_available_webhook_events", _spy_list_events)
    monkeypatch.setattr(ig_page, "list_reports", _spy_list_reports)

    # 1. Trigger ig-flow-search & ig-refresh-seq -> bỏ qua quét catalog/report, trả dash.no_update
    for trig_id in ("ig-flow-search", "ig-refresh-seq"):
        event_calls = 0
        report_calls = 0
        monkeypatch.setattr(
            ig_page.dash,
            "callback_context",
            SimpleNamespace(triggered=[{"prop_id": f"{trig_id}.value", "value": "abc"}], triggered_id=trig_id),
        )
        out = ig_page.refresh_all_integration_lists(
            1,
            None,
            None,
            "abc",
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            ["REPORT_EXPORT_READY"],
        )
        assert len(out) == 17
        assert event_calls == 0
        assert report_calls == 0
        assert out[15] is ig_page.dash.no_update
        assert out[16] is ig_page.dash.no_update

    # 2. Trigger ig-global-refresh-btn & ig-retry-btn -> nạp lại bình thường
    for trig_id in ("ig-global-refresh-btn", "ig-retry-btn"):
        event_calls = 0
        report_calls = 0
        monkeypatch.setattr(
            ig_page.dash,
            "callback_context",
            SimpleNamespace(triggered=[{"prop_id": f"{trig_id}.n_clicks", "value": 1}], triggered_id=trig_id),
        )
        out_glob = ig_page.refresh_all_integration_lists(
            1,
            1,
            1,
            "",
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            ["REPORT_EXPORT_READY"],
        )
        assert len(out_glob) == 17
        assert event_calls == 1
        assert report_calls == 1
        assert isinstance(out_glob[15], list)
        assert isinstance(out_glob[16], list) and len(out_glob[16]) >= 2

    # 3. Gọi trực tiếp không có Dash callback_context (triggered_id ném lỗi) -> fallback trig=None và nạp bình thường
    class _RaisingCtx:
        @property
        def triggered_id(self) -> Any:
            raise RuntimeError("Missing callback context")

    event_calls = 0
    report_calls = 0
    monkeypatch.setattr(ig_page.dash, "callback_context", _RaisingCtx())
    out_direct = ig_page.refresh_all_integration_lists(
        1, None, None, "", None, None, None, None, None, None, None, ["REPORT_EXPORT_READY"]
    )
    assert len(out_direct) == 17
    assert event_calls == 1
    assert report_calls == 1
    assert isinstance(out_direct[15], list)
    assert isinstance(out_direct[16], list) and len(out_direct[16]) >= 2
