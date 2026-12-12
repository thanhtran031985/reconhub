"""Unit tests Bước 3 — Attachment Routes, Client Error API & Global Bug Reporter Shell (TDD)."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, select

from app.core.context import Ctx, Role
from app.db.metadata import metadata, recon_role, recon_sys_event_log, recon_user, recon_user_role
from app.schemas.ops_incident import OpsAttachmentUploadDTO, OpsSupportTicketCreateDTO

PNG_SAMPLE = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"0" * 32


@pytest.fixture()
def web_ops_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db_path = tmp_path / "web_ops.db"
    eng = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    metadata.create_all(eng)
    now = pytest.importorskip("app.core.time").utc_now_naive()

    with eng.begin() as conn:
        for uid, uname, fname in (
            (1, "admin", "Quản trị viên"),
            (2, "op1", "Operator 1"),
            (3, "op2", "Operator 2"),
        ):
            conn.execute(
                recon_user.insert().values(
                    ID=uid,
                    USERNAME=uname,
                    FULL_NAME=fname,
                    PASSWORD_HASH="x",
                    IS_ACTIVE="Y",
                    CREATED_BY="admin",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        conn.execute(
            recon_role.insert().values(
                ID=1,
                CODE="ADMIN",
                NAME="Admin",
                IS_SYSTEM="Y",
                IS_ACTIVE="Y",
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_BY="system",
                UPDATED_AT=now,
            )
        )
        conn.execute(
            recon_role.insert().values(
                ID=2,
                CODE="OPERATOR",
                NAME="Operator",
                IS_SYSTEM="Y",
                IS_ACTIVE="Y",
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_BY="system",
                UPDATED_AT=now,
            )
        )
        conn.execute(recon_user_role.insert().values(USER_ID=1, ROLE_ID=1, ASSIGNED_BY="sys", CREATED_AT=now))
        conn.execute(recon_user_role.insert().values(USER_ID=2, ROLE_ID=2, ASSIGNED_BY="sys", CREATED_AT=now))
        conn.execute(recon_user_role.insert().values(USER_ID=3, ROLE_ID=2, ASSIGNED_BY="sys", CREATED_AT=now))
        from app.services.lookup import ensure_default_lookup_data

        ensure_default_lookup_data(conn)

    import app.db.engine as db_engine
    import app.services.lookup as lookup_svc
    import app.services.ops_incident as ops_svc
    import app.services.perm as perm_svc
    from app.core.config import get_settings

    perm_svc.clear_perm_cache()
    monkeypatch.setattr(db_engine, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(ops_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(lookup_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(perm_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(perm_svc, "effective_menus", lambda ctx, engine=None: {"ops_incidents", "dashboard"})

    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    settings = get_settings()
    monkeypatch.setattr(settings, "RECON_STORAGE_DIR", str(storage_dir))

    return {
        "engine": eng,
        "admin": Ctx(user_id=1, username="admin", full_name="Quản trị viên", roles=[Role.ADMIN]),
        "op1": Ctx(user_id=2, username="op1", full_name="Operator 1", roles=[Role.OPERATOR]),
        "op2": Ctx(user_id=3, username="op2", full_name="Operator 2", roles=[Role.OPERATOR]),
    }


def test_attachment_route_and_client_error_endpoint(web_ops_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    from flask import Flask

    from app.routes.file_routes import file_bp
    from app.routes.ops_routes import _CLIENT_ERROR_RATE_MAP, ops_bp
    from app.services.ops_incident import create_support_ticket

    _CLIENT_ERROR_RATE_MAP.clear()
    res = create_support_ticket(
        web_ops_env["op1"],
        OpsSupportTicketCreateDTO(
            title="Lỗi giao diện dashboard",
            description="Không mở được biểu đồ.",
            page_path="/dashboard",
            attachments=[
                OpsAttachmentUploadDTO(
                    file_name="chart.png",
                    content_base64=base64.b64encode(PNG_SAMPLE).decode("ascii"),
                )
            ],
        ),
    )
    assert res.ok
    att_id = int(res.data["attachments"][0]["id"])

    app = Flask(__name__)
    app.secret_key = "test-secret-ops"
    app.register_blueprint(file_bp)
    app.register_blueprint(ops_bp)
    client = app.test_client()

    current_user: dict[str, Ctx | None] = {"ctx": None}
    import app.routes.file_routes as fr
    import app.routes.ops_routes as oroutes

    monkeypatch.setattr(fr, "get_current_ctx", lambda: current_user["ctx"])
    monkeypatch.setattr(oroutes, "get_current_ctx", lambda: current_user["ctx"])

    # Chưa đăng nhập -> 401
    assert client.get(f"/download/support-attachment/{att_id}").status_code == 401
    assert client.post("/api/ops-client-error", json={"message": "TypeError"}).status_code == 401

    # op2 không phải chủ phiếu -> 403 anti-IDOR
    current_user["ctx"] = web_ops_env["op2"]
    assert client.get(f"/download/support-attachment/{att_id}").status_code == 403

    # op1 (chủ phiếu) tải inline & attachment thành công + Cache-Control no-store + nosniff
    current_user["ctx"] = web_ops_env["op1"]
    resp_inline = client.get(f"/download/support-attachment/{att_id}?inline=1")
    assert resp_inline.status_code == 200
    assert resp_inline.data == PNG_SAMPLE
    assert resp_inline.headers.get("Cache-Control") == "no-store"
    assert resp_inline.headers.get("X-Content-Type-Options") == "nosniff"

    # Admin cũng xem được ảnh để hỗ trợ
    current_user["ctx"] = web_ops_env["admin"]
    assert client.get(f"/download/support-attachment/{att_id}").status_code == 200

    # Client JS error endpoint ghi DB + rate limit
    current_user["ctx"] = web_ops_env["op1"]
    r_err = client.post(
        "/api/ops-client-error",
        json={"message": "Uncaught TypeError: null", "page_path": "/ai-analyst", "browser_info": "1440x900"},
    )
    assert r_err.status_code == 200
    payload = r_err.get_json()
    assert payload["ok"] is True
    assert payload["request_id"].startswith("ui-")

    with web_ops_env["engine"].connect() as conn:
        rows = conn.execute(select(recon_sys_event_log)).mappings().all()
    assert len(rows) == 1
    assert rows[0]["PAGE_PATH"] == "/ai-analyst"

    # Quá ngưỡng rate limit trong cùng cửa sổ -> 429
    statuses = [
        client.post("/api/ops-client-error", json={"message": "spam", "page_path": "/"}).status_code
        for _ in range(20)
    ]
    assert 429 in statuses


def test_shell_global_bug_reporter_placeholders_and_submit(web_ops_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    import app.ui.layout.shell as shell_mod

    monkeypatch.setattr(shell_mod, "get_current_ctx", lambda: None)
    shellless = shell_mod.render_app_shell("/login", False)
    shellless_ids = {
        getattr(n, "id", None)
        for n in _walk_nodes(shellless)
        if isinstance(getattr(n, "id", None), str)
    }
    assert "global-btn-open-bug-report" in shellless_ids

    root = shell_mod.create_shell_layout()
    root_ids = {
        getattr(n, "id", None)
        for n in _walk_nodes(root)
        if isinstance(getattr(n, "id", None), str)
    }
    for req_id in ("global-bug-modal", "global-bug-context-store", "global-bug-attachments-store", "global-bug-submit-btn"):
        assert req_id in root_ids
    assert "global-bug-modal-body" not in root_ids

    # Đã đăng nhập -> header có nút mở Báo lỗi
    hdr = shell_mod.create_header(web_ops_env["op1"], "DEV", "/ai-analyst")
    hdr_ids = {
        getattr(n, "id", None)
        for n in _walk_nodes(hdr)
        if isinstance(getattr(n, "id", None), str)
    }
    assert "global-btn-open-bug-report" in hdr_ids

    # Submit qua helper trong shell
    b64_data = "data:image/png;base64," + base64.b64encode(PNG_SAMPLE).decode("ascii")
    res = shell_mod.submit_global_bug_report_action(
        web_ops_env["op1"],
        title="Lỗi màn AI",
        description="Không tải được dữ liệu",
        priority="P2",
        context_data={"page_path": "/ai-analyst", "browser_info": "1440x900", "request_id": "d8b303ada8ef"},
        attachments=[{"file_name": "pasted.png", "content_base64": b64_data}],
    )
    assert res["ok"] is True
    assert res["ticket_code"].startswith("INC-")


def _walk_nodes(node: Any) -> Any:
    if node is None or isinstance(node, (str, int, float, bool)):
        return
    if isinstance(node, (list, tuple)):
        for item in node:
            yield from _walk_nodes(item)
        return
    yield node
    children = getattr(node, "children", None)
    if children is not None:
        yield from _walk_nodes(children)
