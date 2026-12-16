"""Unit tests cho trang Trung chuyển API (/message-relay) — Task 1014 Bước 4."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import dash_mantine_components as dmc
import pytest
from dash import dcc, no_update
from sqlalchemy import create_engine, text

from app.core.config import get_settings
from app.core.context import Ctx
from app.core.session import invalidate_user_session_cache
from app.db.metadata import metadata, recon_user
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache
from app.services.relay_message import accept_inbound_message, build_workflow_steps
from app.services.relay_route import create_relay_route, ensure_default_mock_route, set_relay_route_active
from app.ui.components.relay_workflow_diagram import (
    render_relay_workflow_diagram,
    render_static_route_flow,
)


def _walk(node: Any) -> list[Any]:
    out: list[Any] = []
    if node is None or isinstance(node, (str, int, float, bool)):
        return out
    if isinstance(node, (list, tuple)):
        for item in node:
            out.extend(_walk(item))
        return out
    out.append(node)
    children = getattr(node, "children", None)
    if children is not None:
        out.extend(_walk(children))
    for prop in ("leftSection", "rightSection", "label", "title", "actions"):
        pval = getattr(node, prop, None)
        if pval is not None and not isinstance(pval, (str, int, float, bool)):
            out.extend(_walk(pval))
    return out


def _find_by_id(root: Any, target_id: Any) -> Any | None:
    for node in _walk(root):
        if getattr(node, "id", None) == target_id:
            return node
    return None


def _all_ids(root: Any) -> list[Any]:
    return [getattr(node, "id", None) for node in _walk(root) if getattr(node, "id", None) is not None]


def _serialize_tree(component: Any) -> str:
    def _conv(obj: Any) -> Any:
        if hasattr(obj, "to_plotly_json"):
            return obj.to_plotly_json()
        if isinstance(obj, (list, tuple)):
            return [_conv(x) for x in obj]
        if isinstance(obj, dict):
            return {str(k): _conv(v) for k, v in obj.items()}
        return obj

    return json.dumps(_conv(component), ensure_ascii=False, default=str)


@pytest.fixture()
def mr_ui_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    invalidate_user_session_cache()
    clear_perm_cache()

    db_file = tmp_path / "message_relay_ui_test.db"
    storage_dir = tmp_path / "storage"
    db_url = f"sqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "test-secret-key-message-relay-ui-1014")
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("RECON_RELAY_ENABLE_MOCK_B", "true")
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)
    sync_from_code(engine)

    monkeypatch.setattr("app.db.engine.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.perm.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.relay_route.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.relay_message.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.relay_heartbeat.get_recon_engine", lambda: engine)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    from tests.conftest import seed_perm_basics

    with engine.begin() as conn:

        def _insert_user(uname: str, fname: str) -> int:
            res = conn.execute(
                recon_user.insert().values(
                    USERNAME=uname,
                    FULL_NAME=fname,
                    PASSWORD_HASH="hash",
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    CREATED_BY="sys",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
            return int(res.inserted_primary_key[0])  # type: ignore[index]

        u_admin = _insert_user("admin_mr", "Admin Relay")
        u_owner = _insert_user("owner_mr", "Owner Relay")
        u_op = _insert_user("operator_mr", "Operator Relay")
        u_viewer = _insert_user("viewer_mr", "Viewer Relay")
        u_noaccess = _insert_user("guest_mr", "No Access")

        seed_perm_basics(
            engine,
            {
                u_admin: ["ADMIN"],
                u_owner: ["TEMPLATE_OWNER"],
                u_op: ["OPERATOR"],
                u_viewer: ["VIEWER"],
            },
            conn=conn,
        )
        # Vai trò tùy chỉnh không có menu message_relay
        role_res = conn.execute(
            text(
                "INSERT INTO RECON_ROLE (CODE, NAME, IS_SYSTEM, IS_ACTIVE, "
                "CREATED_BY, CREATED_AT, UPDATED_BY, UPDATED_AT, ROW_VERSION) "
                "VALUES ('LIMITED_NO_RELAY', 'Limited', 'N', 'Y', 'sys', :now, 'sys', :now, 1)"
            ),
            {"now": now},
        )
        limited_role_id = int(role_res.lastrowid)
        conn.execute(
            text(
                "INSERT INTO RECON_ROLE_MENU (ROLE_ID, MENU_CODE, GRANTED_BY, GRANTED_AT) "
                "VALUES (:rid, 'dashboard', 'sys', :now)"
            ),
            {"rid": limited_role_id, "now": now},
        )
        conn.execute(
            text(
                "INSERT INTO RECON_USER_ROLE (USER_ID, ROLE_ID, ASSIGNED_BY, ASSIGNED_AT, CREATED_AT) "
                "VALUES (:uid, :rid, 'sys', :now, :now)"
            ),
            {"uid": u_noaccess, "rid": limited_role_id, "now": now},
        )

    ctxs = {
        "ADMIN": Ctx(user_id=u_admin, username="admin_mr", full_name="Admin Relay", roles=["ADMIN"]),
        "TEMPLATE_OWNER": Ctx(user_id=u_owner, username="owner_mr", full_name="Owner Relay", roles=["TEMPLATE_OWNER"]),
        "OPERATOR": Ctx(user_id=u_op, username="operator_mr", full_name="Operator Relay", roles=["OPERATOR"]),
        "VIEWER": Ctx(user_id=u_viewer, username="viewer_mr", full_name="Viewer Relay", roles=["VIEWER"]),
        "NO_ACCESS": Ctx(user_id=u_noaccess, username="guest_mr", full_name="No Access", roles=["LIMITED_NO_RELAY"]),
    }

    try:
        yield {"engine": engine, "ctxs": ctxs}
    finally:
        engine.dispose()
        clear_perm_cache()
        invalidate_user_session_cache()
        get_settings.cache_clear()


def _create_sample_route(
    engine: Any,
    admin_ctx: Ctx,
    *,
    code: str = "ERP_SYNC_01",
    activate: bool = True,
    a_secret: str = "super_plain_secret_a_987654321",
    b_cb_secret: str = "super_plain_secret_cb_123456789",
) -> dict[str, Any]:
    res = create_relay_route(
        admin_ctx,
        {
            "code": code,
            "name": "Đồng bộ hóa đơn ERP",
            "b_target_url": "https://partner-b.example.com/api/receive",
            "a_callback_url": "https://system-a.example.com/api/callback",
            "a_health_url": "https://system-a.example.com/health",
            "b_health_url": "https://partner-b.example.com/health",
            "a_secret": a_secret,
            "b_callback_secret": b_cb_secret,
        },
        engine=engine,
        resolver=lambda _h, _p: ["93.184.216.34"],
    )
    assert res.ok and res.data is not None
    detail = dict(res.data)
    if activate:
        act = set_relay_route_active(
            admin_ctx,
            int(detail["id"]),
            True,
            expected_row_version=int(detail["row_version"]),
            engine=engine,
        )
        assert act.ok and act.data is not None
        detail = dict(act.data)
    return detail


class TestRegistrationAndRBACGate:
    def test_page_registered_and_menu_code(self) -> None:
        from app.ui.pages import message_relay as page

        assert page.MENU_CODE == "message_relay"

    def test_unauthenticated_redirects_to_login(
        self, mr_ui_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.ui.pages import message_relay as page

        monkeypatch.setattr(page, "get_current_ctx", lambda: None)
        tree = page.layout()
        loc = _find_by_id(tree, "mr-gate-redirect")
        assert loc is not None
        assert getattr(loc, "href", None) == "/login"

    def test_unauthorized_role_redirects_to_forbidden(
        self, mr_ui_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.ui.pages import message_relay as page

        monkeypatch.setattr(page, "get_current_ctx", lambda: mr_ui_env["ctxs"]["NO_ACCESS"])
        tree = page.layout()
        loc = _find_by_id(tree, "mr-gate-redirect")
        assert loc is not None
        assert getattr(loc, "href", None) == "/forbidden"

    @pytest.mark.parametrize("role_key", ["ADMIN", "TEMPLATE_OWNER", "OPERATOR", "VIEWER"])
    def test_allowed_roles_render_main_tabs(
        self, mr_ui_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch, role_key: str
    ) -> None:
        from app.ui.pages import message_relay as page

        monkeypatch.setattr(page, "get_current_ctx", lambda: mr_ui_env["ctxs"][role_key])
        tree = page.layout()
        assert _find_by_id(tree, "mr-gate-redirect") is None
        tabs = _find_by_id(tree, "mr-main-tabs")
        assert tabs is not None
        assert getattr(tabs, "value", None) == "monitor"


class TestLayoutAdminVsViewerAndInvariants:
    def test_admin_layout_and_modal_no_body_ids_and_no_loading_wrapper(
        self, mr_ui_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.ui.pages import message_relay as page

        monkeypatch.setattr(page, "get_current_ctx", lambda: mr_ui_env["ctxs"]["ADMIN"])
        tree = page.layout()

        # Admin thấy nút Purge & modal Purge, các nút điều hành được bật
        assert _find_by_id(tree, "mr-btn-open-purge") is not None
        assert _find_by_id(tree, "mr-purge-modal") is not None
        assert getattr(_find_by_id(tree, "mr-btn-open-mock"), "disabled", None) is False
        assert getattr(_find_by_id(tree, "mr-rt-btn-new"), "disabled", None) is False
        assert getattr(_find_by_id(tree, "mr-hlth-btn-ping-all"), "disabled", None) is False
        assert getattr(_find_by_id(tree, "mr-hlth-btn-toggle-mock-down"), "disabled", None) is False

        # UI-006: Saved View toolbar & ext-cols slot có mặt ở Tab 1
        assert _find_by_id(tree, "mr-msg-view-select") is not None
        assert _find_by_id(tree, "mr-msg-ext-cols-slot") is not None

        # CAND-UI-004: Không có ID kết thúc bằng '-body' bên trong bất kỳ dmc.Modal nào
        modals = [n for n in _walk(tree) if isinstance(n, dmc.Modal)]
        assert len(modals) >= 5  # mock, delete_route, secret, purge, 2 saved_view modals
        for modal in modals:
            bad_ids = [
                cid
                for cid in _all_ids(modal)
                if isinstance(cid, str) and cid.endswith("-body")
            ]
            assert not bad_ids, f"Modal {modal.id} vi phạm CAND-UI-004 với ID kết thúc bằng -body: {bad_ids}"

        # UI-015: Không bọc dcc.Loading quanh #mr-wf-diagram-slot
        for node in _walk(tree):
            if isinstance(node, dcc.Loading):
                assert _find_by_id(node, "mr-wf-diagram-slot") is None

        # UI-012: Không dựng dmc.Menu lặp trong layout (dùng Tabulator singleton floating menu)
        assert not [n for n in _walk(tree) if isinstance(n, dmc.Menu)]

    def test_viewer_layout_disables_write_and_operate_actions(
        self, mr_ui_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.ui.pages import message_relay as page

        engine = mr_ui_env["engine"]
        _create_sample_route(engine, mr_ui_env["ctxs"]["ADMIN"], code="VIEW_RT_01", activate=True)
        status_code, resp = accept_inbound_message(
            engine,
            "VIEW_RT_01",
            b'{"order_id":"ORD-VIEW-1"}',
            {"Content-Type": "application/json"},
            idempotency_key="idem-viewer-pull-check",
            skip_auth=True,
        )
        assert status_code == 202
        msg_id = int(resp["message_id"])

        monkeypatch.setattr(page, "get_current_ctx", lambda: mr_ui_env["ctxs"]["VIEWER"])
        tree = page.layout()

        assert _find_by_id(tree, "mr-btn-open-purge") is None
        assert _find_by_id(tree, "mr-purge-modal") is None
        for btn_id in (
            "mr-btn-open-mock",
            "mr-btn-replay-b",
            "mr-btn-replay-a",
            "mr-btn-pull-as-a",
            "mr-rt-btn-new",
            "mr-rt-btn-save",
            "mr-rt-btn-toggle-active",
            "mr-rt-btn-rotate-secret",
            "mr-rt-btn-delete",
            "mr-hlth-btn-ping-all",
            "mr-hlth-btn-toggle-mock-down",
        ):
            btn = _find_by_id(tree, btn_id)
            assert btn is not None, f"Thiếu nút {btn_id}"
            assert getattr(btn, "disabled", False) is True, f"Viewer phải thấy nút {btn_id} ở trạng thái disabled"

        # Ngay cả khi cb_load_msg_detail nhận perms giả mạo, Viewer vẫn bị khóa nút Replay/Pull
        monkeypatch.setattr(page, "dash_ctx", SimpleNamespace(triggered_id="mr-selected-msg-store", triggered=[]))
        detail_res = page.cb_load_msg_detail(
            msg_id,
            0,
            0,
            "A_IN",
            "payload",
            {"can_operate": True, "can_edit": True, "mock_b_enabled": True},
        )
        assert detail_res[5] is True  # mr-btn-replay-b disabled
        assert detail_res[6] is True  # mr-btn-replay-a disabled
        assert detail_res[7] is True  # mr-btn-pull-as-a disabled


class TestWorkflowDiagramStatesAndStaticFlow:
    @pytest.mark.parametrize(
        ("overall", "b_status", "a_push", "hops", "expected_tones"),
        [
            ("ACCEPTED", "PENDING_SEND", "NOT_READY", [{"HOP_TYPE": "A_IN", "HTTP_STATUS": 202}], {"A_IN": "tone-ok"}),
            (
                "WAITING_B_RESULT",
                "WAITING_B_RESULT",
                "NOT_READY",
                [{"HOP_TYPE": "A_IN", "HTTP_STATUS": 202}, {"HOP_TYPE": "B_ACK", "HTTP_STATUS": 202}],
                {"B_ACK": "tone-ok", "B_CALLBACK": "tone-info"},
            ),
            (
                "COMPLETED",
                "CALLBACK_RECEIVED",
                "DELIVERED",
                [
                    {"HOP_TYPE": "A_IN", "HTTP_STATUS": 202},
                    {"HOP_TYPE": "B_ACK", "HTTP_STATUS": 202},
                    {"HOP_TYPE": "B_CALLBACK", "HTTP_STATUS": 200},
                    {"HOP_TYPE": "PUSH_TO_A", "HTTP_STATUS": 200},
                ],
                {"A_IN": "tone-ok", "B_ACK": "tone-ok", "B_CALLBACK": "tone-ok", "PUSH_A": "tone-ok"},
            ),
            (
                "TIMEOUT_WAITING_B",
                "TIMEOUT_WAITING_B",
                "NOT_READY",
                [{"HOP_TYPE": "A_IN", "HTTP_STATUS": 202}, {"HOP_TYPE": "TIMEOUT", "ERROR_MESSAGE": "Quá hạn"}],
                {"B_CALLBACK": "tone-warn"},
            ),
            (
                "B_ERROR",
                "CALLBACK_ERROR",
                "DELIVERED",
                [{"HOP_TYPE": "B_CALLBACK", "ERROR_MESSAGE": "Lỗi nghiệp vụ"}],
                {"B_CALLBACK": "tone-crit"},
            ),
            (
                "DLQ",
                "DLQ",
                "NOT_READY",
                [{"HOP_TYPE": "SEND_TO_B", "HTTP_STATUS": 500, "ERROR_MESSAGE": "500"}],
                {"B_ACK": "tone-crit"},
            ),
        ],
    )
    def test_render_relay_workflow_diagram_key_states(
        self,
        overall: str,
        b_status: str,
        a_push: str,
        hops: list[dict[str, Any]],
        expected_tones: dict[str, str],
    ) -> None:
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        msg_row = {
            "OVERALL_STATUS": overall,
            "B_STATUS": b_status,
            "A_PUSH_STATUS": a_push,
            "REQ_PAYLOAD_BYTES": 128,
            "B_ATTEMPT_COUNT": 1,
            "A_PUSH_ATTEMPT_COUNT": 1,
            "A_PULL_COUNT": 0,
            "B_ACK_REF": "ACK-001",
            "CREATED_AT": now,
        }
        steps = build_workflow_steps(msg_row, hops)
        diagram = render_relay_workflow_diagram(steps, selected_step_key="B_CALLBACK", clickable=True)

        for step_key in ("A_IN", "B_ACK", "B_CALLBACK", "PUSH_A", "PULL_A"):
            btn = _find_by_id(diagram, {"type": "mr-wf-step-btn", "step_key": step_key})
            assert btn is not None
            cls = str(getattr(btn, "className", ""))
            if step_key == "B_CALLBACK":
                assert "is-selected" in cls
            else:
                assert "is-selected" not in cls
            if step_key in expected_tones:
                assert expected_tones[step_key] in cls

    def test_render_static_route_flow_empty_and_configured(self) -> None:
        empty_node = render_static_route_flow(None)
        assert "Chọn một tuyến" in _serialize_tree(empty_node)

        flow = render_static_route_flow(
            {
                "code": "ERP_ORDER",
                "is_active": True,
                "a_auth_mode": "HMAC_SHA256",
                "b_http_method": "POST",
                "b_target_url": "https://partner-b.example.com/orders",
                "b_auth_type": "BEARER",
                "b_callback_embed_mode": "JSON_BODY",
                "b_wait_timeout_sec": 180,
                "a_push_enabled": True,
                "a_callback_url": "https://system-a.example.com/cb",
                "max_retries": 4,
            }
        )
        dumped = _serialize_tree(flow)
        assert "POST /api/v1/relay/ERP_ORDER" in dumped
        assert "https://partner-b.example.com/orders" in dumped
        assert "JSON Body" in dumped
        assert "GET /api/v1/relay/messages/{correlation_id}" in dumped


class TestUI015StepSelectionGuard:
    def test_empty_or_zero_clicks_returns_no_update(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from app.ui.pages import message_relay as page

        fake_ctx = SimpleNamespace(
            triggered_id={"type": "mr-wf-step-btn", "step_key": "B_ACK"},
            triggered=[{"prop_id": '{"step_key":"B_ACK","type":"mr-wf-step-btn"}.n_clicks', "value": 0}],
        )
        monkeypatch.setattr(page, "dash_ctx", fake_ctx)
        res = page.cb_select_wf_step([0, 0, 0, 0, 0], "A_IN", {"id": 1, "steps": [], "hops": []}, "payload")
        assert res == (no_update, no_update, no_update)

        fake_ctx_none = SimpleNamespace(triggered_id=None, triggered=[])
        monkeypatch.setattr(page, "dash_ctx", fake_ctx_none)
        res_none = page.cb_select_wf_step([0, 0, 0, 0, 0], "A_IN", {"id": 1, "steps": [], "hops": []}, "payload")
        assert res_none == (no_update, no_update, no_update)

    def test_clicking_already_selected_step_returns_no_update(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from app.ui.pages import message_relay as page

        fake_ctx = SimpleNamespace(
            triggered_id={"type": "mr-wf-step-btn", "step_key": "A_IN"},
            triggered=[{"prop_id": '{"step_key":"A_IN","type":"mr-wf-step-btn"}.n_clicks', "value": 2}],
        )
        monkeypatch.setattr(page, "dash_ctx", fake_ctx)
        res = page.cb_select_wf_step([2, 0, 0, 0, 0], "A_IN", {"id": 1, "steps": [], "hops": []}, "payload")
        assert res == (no_update, no_update, no_update)

    def test_clicking_different_step_updates_selection(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from app.ui.pages import message_relay as page

        fake_ctx = SimpleNamespace(
            triggered_id={"type": "mr-wf-step-btn", "step_key": "B_CALLBACK"},
            triggered=[{"prop_id": '{"step_key":"B_CALLBACK","type":"mr-wf-step-btn"}.n_clicks', "value": 1}],
        )
        monkeypatch.setattr(page, "dash_ctx", fake_ctx)
        detail = {
            "id": 42,
            "correlation_id": "rl_demo_42",
            "steps": [{"step_key": "B_CALLBACK", "label": "B xử lý & Callback", "status": "DONE"}],
            "hops": [{"hop_type": "B_CALLBACK", "http_status": 200, "req_snippet": '{"status":"SUCCESS"}'}],
        }
        next_step, wf_node, insp_node = page.cb_select_wf_step([0, 0, 1, 0, 0], "A_IN", detail, "payload")
        assert next_step == "B_CALLBACK"
        assert wf_node is not no_update
        assert insp_node is not no_update
        cb_btn = _find_by_id(wf_node, {"type": "mr-wf-step-btn", "step_key": "B_CALLBACK"})
        assert cb_btn is not None and "is-selected" in str(cb_btn.className)


class TestSEC001ActiveRouteLockAndZeroSecretLeak:
    def test_active_route_locks_form_and_keeps_deactivate_enabled(
        self, mr_ui_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.ui.pages import message_relay as page

        engine = mr_ui_env["engine"]
        admin_ctx = mr_ui_env["ctxs"]["ADMIN"]
        plain_a = "plain_a_secret_never_leak_999999"
        plain_cb = "plain_cb_secret_never_leak_888888"

        route = _create_sample_route(
            engine,
            admin_ctx,
            code="ACTIVE_LOCK_01",
            activate=True,
            a_secret=plain_a,
            b_cb_secret=plain_cb,
        )
        # Tạo thêm 1 message trên tuyến này để kiểm tra không lộ secret qua Tab 1 Store/DOM
        status_code, _ = accept_inbound_message(
            engine,
            "ACTIVE_LOCK_01",
            b'{"order_id":"ORD-1","api_key":"top_secret_val"}',
            {"Content-Type": "application/json", "Authorization": f"Bearer {plain_a}"},
            idempotency_key="idem-sec-test-1",
            skip_auth=True,
        )
        assert status_code == 202

        monkeypatch.setattr(page, "get_current_ctx", lambda: admin_ctx)
        tree = page.layout()

        # SEC-001: tuyến đang bật -> khóa toàn bộ input cấu hình + Lưu + Xóa; giữ nút Khóa tuyến mở
        for fid in page._ROUTE_FORM_FIELD_IDS:
            field = _find_by_id(tree, fid)
            assert field is not None, f"Thiếu trường {fid}"
            assert getattr(field, "disabled", False) is True, f"Trường {fid} phải bị khóa khi tuyến đang bật"

        save_btn = _find_by_id(tree, "mr-rt-btn-save")
        del_btn = _find_by_id(tree, "mr-rt-btn-delete")
        tog_btn = _find_by_id(tree, "mr-rt-btn-toggle-active")
        assert getattr(save_btn, "disabled", False) is True
        assert getattr(del_btn, "disabled", False) is True
        assert getattr(tog_btn, "disabled", True) is False
        assert getattr(tog_btn, "children", None) == "Khóa tuyến"

        # Zero secret leak trong toàn bộ DOM và dcc.Store
        dumped = _serialize_tree(tree)
        assert plain_a not in dumped
        assert plain_cb not in dumped
        assert "top_secret_val" not in dumped
        assert "_ENC" not in dumped
        assert "A_SECRET_ENC" not in dumped
        assert "B_CALLBACK_SECRET_ENC" not in dumped
        assert "gAAAAA" not in dumped

        # Khi tuyến bị khóa (IS_ACTIVE=False), cb_sync_route_lock_states mở khóa form + Lưu + Xóa
        locked_detail = {**route, "is_active": False}
        perms = {"can_edit": True, "can_operate": True, "can_purge": True, "mock_b_enabled": True}
        prev_state = {"is_persisted": True, "is_active": True, "can_edit": True}
        res_unlocked = page.cb_sync_route_lock_states(locked_detail, perms, prev_state)
        assert res_unlocked[1] is False  # save_disabled
        assert res_unlocked[2] is False  # toggle_disabled
        assert res_unlocked[3] == "Bật tuyến"
        assert res_unlocked[6] is False  # delete_disabled
        # mr-rt-code vẫn khóa vì là tuyến đã lưu (code bất biến), các field khác mở khóa
        assert res_unlocked[7] is True
        assert all(val is False for val in res_unlocked[8:])

        # UI-015: gọi lại với cùng prev_state -> toàn bộ trả no_update
        res_same = page.cb_sync_route_lock_states(locked_detail, perms, res_unlocked[0])
        assert all(item is no_update for item in res_same)

    def test_secret_modal_close_clears_plain_secret_from_dom(self) -> None:
        from app.ui.pages import message_relay as page

        assert page.cb_secret_modal_actions(0) == (no_update, no_update)
        opened, display_val = page.cb_secret_modal_actions(1)
        assert opened is False
        assert display_val == ""

    def test_secret_modal_hardened_and_copy_never_writes_store(
        self, mr_ui_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import dash._callback as dash_cb

        from app.ui.pages import message_relay as page

        monkeypatch.setattr(page, "get_current_ctx", lambda: mr_ui_env["ctxs"]["ADMIN"])
        tree = page.layout()

        secret_modal = _find_by_id(tree, "mr-secret-modal")
        assert secret_modal is not None
        assert getattr(secret_modal, "withCloseButton", None) is False
        assert getattr(secret_modal, "closeOnEscape", None) is False
        assert getattr(secret_modal, "closeOnClickOutside", None) is False

        copy_callbacks = [
            cb
            for cb in dash_cb.GLOBAL_CALLBACK_LIST
            if any(inp.get("id") == "mr-secret-btn-copy" for inp in cb.get("inputs", []))
        ]
        assert copy_callbacks, "Phải đăng ký clientside callback sao chép khóa bí mật cho mr-secret-btn-copy"
        for cb in copy_callbacks:
            assert "mr-copy-payload-store" not in str(cb.get("output") or ""), (
                "mr-secret-btn-copy tuyệt đối không được ghi khóa bí mật vào mr-copy-payload-store"
            )
            assert cb.get("clientside_function") is not None

    def test_viewer_with_forged_perms_rejected_by_mock_submit_and_health_toggle(
        self, mr_ui_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.ui.pages import message_relay as page

        engine = mr_ui_env["engine"]
        admin_ctx = mr_ui_env["ctxs"]["ADMIN"]
        viewer_ctx = mr_ui_env["ctxs"]["VIEWER"]

        mock_res = ensure_default_mock_route(admin_ctx, engine=engine)
        assert mock_res.ok and isinstance(mock_res.data, dict)
        mock_route_id = int(mock_res.data["id"])

        forged_perms = {
            "can_edit": True,
            "can_operate": True,
            "can_purge": True,
            "mock_b_enabled": True,
        }
        monkeypatch.setattr(page, "get_current_ctx", lambda: viewer_ctx)

        # 1. Viewer giả mạo perms bấm gửi Mock B -> service server-side phải chặn (403)
        monkeypatch.setattr(page, "dash_ctx", SimpleNamespace(triggered_id="mr-mock-btn-submit", triggered=[{"value": 1}]))
        mock_out = page.cb_mock_modal_actions(
            0,
            0,
            1,
            str(mock_route_id),
            "SUCCESS",
            150,
            False,
            '{"order_id": "FORGED-01"}',
            0,
            forged_perms,
        )
        assert mock_out[0] is no_update  # không đóng modal thành công
        assert mock_out[3] is not None and mock_out[3] is not no_update  # hiển thị cảnh báo lỗi trong modal
        assert isinstance(mock_out[11], list) and mock_out[11][0]["color"] == "red"
        with engine.connect() as conn:
            msg_cnt = conn.execute(text("SELECT COUNT(*) FROM RECON_RELAY_MESSAGE")).scalar_one()
        assert int(msg_cnt) == 0

        # 2. Viewer giả mạo perms bấm bật/tắt Mock B DOWN -> service server-side phải chặn
        monkeypatch.setattr(
            page,
            "dash_ctx",
            SimpleNamespace(triggered_id="mr-hlth-btn-toggle-mock-down", triggered=[{"value": 1}]),
        )
        hlth_out = page.cb_health_tab(
            "",
            0,
            None,
            1,
            0,
            0,
            "UP",
            forged_perms,
        )
        assert hlth_out[2] == "UP"  # không đổi sang DOWN
        assert isinstance(hlth_out[6], list) and hlth_out[6][0]["color"] == "red"

    def test_strip_route_secrets_removes_sensitive_keys_keeps_safe_flags(self) -> None:
        from app.ui.pages.message_relay import _strip_route_secrets

        raw = {
            "id": 1,
            "code": "RT_SAFE",
            "has_a_secret": True,
            "b_callback_token_key": "callback.token",
            "a_auth_mode": "HMAC_SHA256",
            "A_SECRET_ENC": "gAAAAAB_encrypted",
            "B_CALLBACK_SECRET_ENC": "gAAAAAB_encrypted2",
            "plain_a_secret": "rla_leak",
            "plain_b_callback_secret": "rlcb_leak",
            "a_secret": "raw_leak",
        }
        cleaned = _strip_route_secrets(raw)
        assert cleaned is not None
        assert cleaned["id"] == 1
        assert cleaned["has_a_secret"] is True
        assert cleaned["b_callback_token_key"] == "callback.token"
        assert cleaned["a_auth_mode"] == "HMAC_SHA256"
        for forbidden in ("A_SECRET_ENC", "B_CALLBACK_SECRET_ENC", "plain_a_secret", "plain_b_callback_secret", "a_secret"):
            assert forbidden not in cleaned
