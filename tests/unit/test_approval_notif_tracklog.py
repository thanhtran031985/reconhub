"""Unit tests Bước 2 Task 1002 — RECON_APPROVAL_NOTIF_LOG, Track Log đa kênh & Actor Access Helpers."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect
from sqlalchemy.dialects import oracle, sqlite
from sqlalchemy.engine import Engine
from sqlalchemy.schema import CreateTable

from app.core.context import Ctx
from app.core.time import utc_now_naive
from app.db.metadata import (
    metadata,
    recon_approval_delegation,
    recon_approval_instance,
    recon_approval_notif_log,
    recon_approval_policy,
    recon_approval_policy_step,
    recon_approval_step_task,
    recon_data_source,
    recon_issue,
    recon_role,
    recon_run,
    recon_template,
    recon_user,
    recon_user_role,
)
from app.repo import approval_repo
from app.services import approval_workflow as wf_svc
from app.services.menu_sync import sync_from_code
from app.services.schema_drift import check_live_drift
from app.ui.components.approval_flow_diagram import render_approval_history_modal_content


def test_notif_log_table_compile_sqlite_and_oracle() -> None:
    ddl_sqlite = str(CreateTable(recon_approval_notif_log).compile(dialect=sqlite.dialect()))
    ddl_oracle = str(CreateTable(recon_approval_notif_log).compile(dialect=oracle.dialect()))
    assert "RECON_APPROVAL_NOTIF_LOG" in ddl_sqlite
    assert "RECON_APPROVAL_NOTIF_LOG" in ddl_oracle
    cols = {c.name for c in recon_approval_notif_log.columns}
    assert {
        "ID",
        "INSTANCE_ID",
        "ROUND_NO",
        "STEP_NO",
        "EVENT_TYPE",
        "CHANNEL",
        "RECIPIENT",
        "STATUS",
        "ERROR_DETAIL",
        "SENT_AT",
    }.issubset(cols)


def test_migration_0040_upgrade_downgrade_and_drift(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "mig_0040.db"
    url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", url)

    from app.core.config import get_settings

    get_settings.cache_clear()

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)

    command.upgrade(cfg, "head")
    eng = create_engine(url)
    insp = inspect(eng)
    assert "RECON_APPROVAL_NOTIF_LOG" in set(insp.get_table_names())
    drift = check_live_drift(eng)
    notif_drifts = [d for d in (drift.get("drifts") or []) if d.get("table") == "RECON_APPROVAL_NOTIF_LOG"]
    assert notif_drifts == [], f"Unexpected drift on RECON_APPROVAL_NOTIF_LOG after upgrade: {notif_drifts}"

    command.downgrade(cfg, "0039_ai_engineering_playbook")
    insp_after_down = inspect(eng)
    assert "RECON_APPROVAL_NOTIF_LOG" not in set(insp_after_down.get_table_names())

    command.upgrade(cfg, "head")
    insp_reup = inspect(eng)
    assert "RECON_APPROVAL_NOTIF_LOG" in set(insp_reup.get_table_names())
    drift_reup = check_live_drift(eng)
    notif_drifts_reup = [d for d in (drift_reup.get("drifts") or []) if d.get("table") == "RECON_APPROVAL_NOTIF_LOG"]
    assert notif_drifts_reup == []


@pytest.fixture()
def notif_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db_file = tmp_path / "notif_tracklog.db"
    url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", url)

    from app.core.config import get_settings

    get_settings.cache_clear()

    eng: Engine = create_engine(url)
    metadata.create_all(eng)
    sync_from_code(eng)

    monkeypatch.setattr("app.db.engine.get_recon_engine", lambda: eng)
    monkeypatch.setattr("app.services.perm.get_recon_engine", lambda: eng)
    monkeypatch.setattr("app.services.approval_workflow.get_recon_engine", lambda: eng)

    now = utc_now_naive()
    with eng.begin() as conn:
        for r_code, r_name in (("ADMIN", "Quản trị hệ thống"), ("OPERATOR", "Vận hành")):
            existing_r = conn.execute(
                recon_role.select().where(recon_role.c.CODE == r_code)
            ).mappings().first()
            if existing_r is None:
                conn.execute(
                    recon_role.insert().values(
                        CODE=r_code,
                        NAME=r_name,
                        IS_ACTIVE="Y",
                        CREATED_BY="system",
                        CREATED_AT=now,
                        UPDATED_BY="system",
                        UPDATED_AT=now,
                    )
                )
        role_admin_id = conn.execute(
            recon_role.select().where(recon_role.c.CODE == "ADMIN")
        ).mappings().first()["ID"]
        role_op_id = conn.execute(
            recon_role.select().where(recon_role.c.CODE == "OPERATOR")
        ).mappings().first()["ID"]

        conn.execute(
            recon_user.insert(),
            [
                {
                    "USERNAME": "admin_u",
                    "PASSWORD_HASH": "x",
                    "FULL_NAME": "Admin",
                    "EMAIL": "admin@example.com",
                    "IS_ACTIVE": "Y",
                    "CREATED_BY": "system",
                    "CREATED_AT": now,
                    "UPDATED_AT": now,
                },
                {
                    "USERNAME": "submitter_u",
                    "PASSWORD_HASH": "x",
                    "FULL_NAME": "Submitter",
                    "EMAIL": "sub@example.com",
                    "IS_ACTIVE": "Y",
                    "CREATED_BY": "system",
                    "CREATED_AT": now,
                    "UPDATED_AT": now,
                },
                {
                    "USERNAME": "approver_ok",
                    "PASSWORD_HASH": "x",
                    "FULL_NAME": "Approver OK",
                    "EMAIL": "approver@example.com",
                    "IS_ACTIVE": "Y",
                    "CREATED_BY": "system",
                    "CREATED_AT": now,
                    "UPDATED_AT": now,
                },
                {
                    "USERNAME": "approver_no_email",
                    "PASSWORD_HASH": "x",
                    "FULL_NAME": "Approver No Email",
                    "EMAIL": None,
                    "IS_ACTIVE": "Y",
                    "CREATED_BY": "system",
                    "CREATED_AT": now,
                    "UPDATED_AT": now,
                },
                {
                    "USERNAME": "delegate_u",
                    "PASSWORD_HASH": "x",
                    "FULL_NAME": "Delegate User",
                    "EMAIL": "del@example.com",
                    "IS_ACTIVE": "Y",
                    "CREATED_BY": "system",
                    "CREATED_AT": now,
                    "UPDATED_AT": now,
                },
                {
                    "USERNAME": "outsider_u",
                    "PASSWORD_HASH": "x",
                    "FULL_NAME": "Outsider User",
                    "EMAIL": "out@example.com",
                    "IS_ACTIVE": "Y",
                    "CREATED_BY": "system",
                    "CREATED_AT": now,
                    "UPDATED_AT": now,
                },
            ],
        )
        users_by_name = {
            r["USERNAME"]: int(r["ID"])
            for r in conn.execute(recon_user.select()).mappings().fetchall()
        }
        conn.execute(
            recon_user_role.insert(),
            [
                {
                    "USER_ID": users_by_name["admin_u"],
                    "ROLE_ID": role_admin_id,
                    "ASSIGNED_BY": "system",
                    "ASSIGNED_AT": now,
                    "CREATED_AT": now,
                },
                {
                    "USER_ID": users_by_name["submitter_u"],
                    "ROLE_ID": role_op_id,
                    "ASSIGNED_BY": "system",
                    "ASSIGNED_AT": now,
                    "CREATED_AT": now,
                },
                {
                    "USER_ID": users_by_name["approver_ok"],
                    "ROLE_ID": role_op_id,
                    "ASSIGNED_BY": "system",
                    "ASSIGNED_AT": now,
                    "CREATED_AT": now,
                },
                {
                    "USER_ID": users_by_name["approver_no_email"],
                    "ROLE_ID": role_op_id,
                    "ASSIGNED_BY": "system",
                    "ASSIGNED_AT": now,
                    "CREATED_AT": now,
                },
                {
                    "USER_ID": users_by_name["delegate_u"],
                    "ROLE_ID": role_op_id,
                    "ASSIGNED_BY": "system",
                    "ASSIGNED_AT": now,
                    "CREATED_AT": now,
                },
                {
                    "USER_ID": users_by_name["outsider_u"],
                    "ROLE_ID": role_op_id,
                    "ASSIGNED_BY": "system",
                    "ASSIGNED_AT": now,
                    "CREATED_AT": now,
                },
            ],
        )

        # Tạo policy + instance + step_task + issue
        pol_res = conn.execute(
            recon_approval_policy.insert().values(
                CODE="POL_TEST_NOTIF",
                NAME="Quy trình test thông báo",
                ENTITY_TYPE="ISSUE",
                TRIGGER_MODE="MANUAL_SUBMIT",
                MAKER_CHECKER_MODE="NO_SELF_APPROVE",
                IS_ACTIVE="Y",
                PRIORITY=10,
                POLICY_VERSION=1,
                CREATED_BY="admin_u",
                CREATED_AT=now,
                UPDATED_BY="admin_u",
                UPDATED_AT=now,
            )
        )
        pol_id = int(pol_res.inserted_primary_key[0])
        conn.execute(
            recon_approval_policy_step.insert().values(
                POLICY_ID=pol_id,
                STEP_NO=1,
                STEP_NAME="Kiểm tra cấp 1",
                APPROVER_TYPE="USERS",
                APPROVER_REFS_JSON=["approver_ok", "approver_no_email"],
                APPROVAL_MODE="ANY_ONE",
                SEND_BACK_TARGET="SUBMITTER",
                NOTIFY_CHANNELS_JSON=json.dumps(["IN_APP", "EMAIL", "CHAT"]),
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        snap = {
            "id": pol_id,
            "code": "POL_TEST_NOTIF",
            "name": "Quy trình test thông báo",
            "policy_version": 1,
            "maker_checker_mode": "NO_SELF_APPROVE",
            "steps": [
                {
                    "step_no": 1,
                    "step_name": "Kiểm tra cấp 1",
                    "approver_type": "USERS",
                    "approver_refs": ["approver_ok", "approver_no_email"],
                    "approval_mode": "ANY_ONE",
                    "notify_channels": ["IN_APP", "EMAIL", "CHAT"],
                }
            ],
        }
        ds_id = int(
            conn.execute(
                recon_data_source.insert().values(
                    NAME="DS Test Notif",
                    ENV="TEST",
                    PURPOSE="SOURCE",
                    DB_TYPE="ORACLE",
                    HOST="localhost",
                    PORT=1521,
                    SERVICE_NAME="XEPDB1",
                    USERNAME="readonly",
                    PASSWORD_ENC="enc",
                    IS_ACTIVE="Y",
                    CREATED_BY="admin_u",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            ).inserted_primary_key[0]
        )
        tmpl_id = int(
            conn.execute(
                recon_template.insert().values(
                    CODE="TMPL_NOTIF_1002",
                    NAME="Template Notif",
                    DESCRIPTION="Test",
                    OWNER="admin_u",
                    STATUS="ACTIVE",
                    CURRENT_VERSION=1,
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            ).inserted_primary_key[0]
        )
        run_id = int(
            conn.execute(
                recon_run.insert().values(
                    TEMPLATE_ID=tmpl_id,
                    TEMPLATE_VERSION=1,
                    PROFILE_CODE="DEFAULT",
                    DATA_SOURCE_ID=ds_id,
                    STATUS="DONE",
                    P_FROM=now,
                    P_TO=now,
                    CREATED_BY="submitter_u",
                    CREATED_AT=now,
                )
            ).inserted_primary_key[0]
        )
        iss_res = conn.execute(
            recon_issue.insert().values(
                TEMPLATE_ID=tmpl_id,
                PROFILE_CODE="DEFAULT",
                KEY_TEXT="ISS-1002-1",
                KEY_HASH="kh_1002_1",
                FIRST_RUN_ID=run_id,
                LAST_RUN_ID=run_id,
                STATUS="OPEN",
                NOTE="Chênh lệch test notif",
                APPROVAL_STATE="IN_PROGRESS",
                UPDATED_BY="submitter_u",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )
        issue_id = int(iss_res.inserted_primary_key[0])
        inst_res = conn.execute(
            recon_approval_instance.insert().values(
                ENTITY_TYPE="ISSUE",
                ENTITY_ID=issue_id,
                POLICY_ID=pol_id,
                POLICY_CODE="POL_TEST_NOTIF",
                POLICY_VERSION=1,
                POLICY_SNAPSHOT_JSON=snap,
                SNAPSHOT_SHA256="0" * 64,
                ROUND_NO=1,
                CURRENT_STEP_NO=1,
                STATUS="IN_PROGRESS",
                SUBMITTED_BY="submitter_u",
                SUBMITTED_AT=now,
            )
        )
        inst_id = int(inst_res.inserted_primary_key[0])
        conn.execute(
            recon_issue.update()
            .where(recon_issue.c.ID == issue_id)
            .values(APPROVAL_INSTANCE_ID=inst_id)
        )
        conn.execute(
            recon_approval_step_task.insert().values(
                INSTANCE_ID=inst_id,
                ROUND_NO=1,
                STEP_NO=1,
                STEP_NAME="Kiểm tra cấp 1",
                ASSIGNED_TYPE="USERS",
                ASSIGNED_REFS_JSON=["approver_ok", "approver_no_email"],
                APPROVAL_MODE="ANY_ONE",
                STATUS="PENDING",
                CREATED_AT=now,
            )
        )
        # Ủy quyền từ approver_ok -> delegate_u
        conn.execute(
            recon_approval_delegation.insert().values(
                FROM_USER_ID=users_by_name["approver_ok"],
                TO_USER_ID=users_by_name["delegate_u"],
                ENTITY_TYPE="ISSUE",
                POLICY_ID=pol_id,
                VALID_FROM=now - timedelta(hours=1),
                VALID_TO=now + timedelta(hours=2),
                REASON="Nghỉ phép",
                IS_ACTIVE="Y",
                CREATED_BY="admin_u",
                CREATED_AT=now,
            )
        )

    return {
        "engine": eng,
        "users": users_by_name,
        "policy_id": pol_id,
        "issue_id": issue_id,
        "instance_id": inst_id,
    }


def test_dispatch_multi_channel_notifications_logs_and_track_log(
    notif_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    eng: Engine = notif_env["engine"]
    inst_id: int = notif_env["instance_id"]
    issue_id: int = notif_env["issue_id"]
    uid_map: dict[str, int] = notif_env["users"]

    monkeypatch.setattr("app.services.approval_workflow.notify_user", lambda *a, **kw: True)
    monkeypatch.setattr(
        "app.services.approval_workflow.dispatch_event_mail",
        lambda *a, **kw: {"ok": False, "code": "SMTP_ERROR", "message": "SMTP connection refused (550)"},
    )
    monkeypatch.setattr("app.services.approval_workflow.send_system_chat_notification", lambda *a, **kw: True)

    wf_svc._dispatch_multi_channel_notifications(
        eng,
        [
            {
                "instance_id": inst_id,
                "round_no": 1,
                "step_no": 1,
                "recipients": ["approver_ok", "approver_no_email"],
                "channels": ["IN_APP", "EMAIL", "CHAT"],
                "event_type": "APPROVAL_REQUESTED",
                "title": "Yêu cầu duyệt Cấp 1",
                "message": "Vui lòng kiểm tra hồ sơ",
                "link": f"/issues?issue_id={issue_id}",
                "related_type": "ISSUE",
                "related_id": issue_id,
            }
        ],
    )

    with eng.connect() as conn:
        logs = approval_repo.list_notif_logs_by_instance(conn, inst_id)
        assert len(logs) == 6
        by_key = {(r["channel"], r["recipient"]): r for r in logs}
        assert by_key[("IN_APP", "approver_ok")]["status"] == "SENT"
        assert by_key[("IN_APP", "approver_no_email")]["status"] == "SENT"
        assert by_key[("EMAIL", "approver_ok")]["status"] == "FAILED"
        assert "SMTP connection refused" in (by_key[("EMAIL", "approver_ok")]["error_detail"] or "")
        assert by_key[("EMAIL", "approver_no_email")]["status"] == "SKIPPED"
        assert by_key[("CHAT", "approver_ok")]["status"] == "SENT"
        assert by_key[("CHAT", "approver_no_email")]["status"] == "SENT"

        ctx_admin = Ctx(user_id=uid_map["admin_u"], username="admin_u", full_name="Admin", roles=["ADMIN"])
        timeline = wf_svc.build_entity_approval_timeline_in_conn(conn, ctx_admin, "ISSUE", issue_id)

    assert len(timeline["notification_logs"]) == 6
    notif_events = [ev for ev in timeline["track_log"] if ev.get("event_type") == "NOTIFICATION"]
    assert len(notif_events) == 6
    assert any(ev["actor"] == "[EMAIL] approver_ok" and ev["notif_status"] == "FAILED" for ev in notif_events)
    assert any(ev["actor"] == "[IN_APP] approver_ok" and ev["notif_status"] == "SENT" for ev in notif_events)
    assert any(ev["actor"] == "[EMAIL] approver_no_email" and ev["notif_status"] == "SKIPPED" for ev in notif_events)

    modal_content = render_approval_history_modal_content(timeline)
    rendered_str = str(modal_content)
    assert "IN_APP" in rendered_str
    assert "EMAIL" in rendered_str
    assert "CHAT" in rendered_str
    assert "Đã gửi" in rendered_str
    assert "Lỗi" in rendered_str
    assert "Bỏ qua" in rendered_str


def test_can_user_access_approval_instance_and_list_accessible(notif_env: dict[str, Any]) -> None:
    eng: Engine = notif_env["engine"]
    inst_id: int = notif_env["instance_id"]
    uid_map: dict[str, int] = notif_env["users"]

    ctx_admin = Ctx(user_id=uid_map["admin_u"], username="admin_u", full_name="Admin", roles=["ADMIN"])
    ctx_sub = Ctx(user_id=uid_map["submitter_u"], username="submitter_u", full_name="Sub", roles=["OPERATOR"])
    ctx_app = Ctx(user_id=uid_map["approver_ok"], username="approver_ok", full_name="App", roles=["OPERATOR"])
    ctx_del = Ctx(user_id=uid_map["delegate_u"], username="delegate_u", full_name="Del", roles=["OPERATOR"])
    ctx_out = Ctx(user_id=uid_map["outsider_u"], username="outsider_u", full_name="Out", roles=["OPERATOR"])

    with eng.connect() as conn:
        assert wf_svc.can_user_access_approval_instance_in_conn(conn, ctx_admin, inst_id) is True
        assert wf_svc.can_user_access_approval_instance_in_conn(conn, ctx_sub, inst_id) is True
        assert wf_svc.can_user_access_approval_instance_in_conn(conn, ctx_app, inst_id) is True
        assert wf_svc.can_user_access_approval_instance_in_conn(conn, ctx_del, inst_id) is True
        assert wf_svc.can_user_access_approval_instance_in_conn(conn, ctx_out, inst_id) is False
        assert wf_svc.can_user_access_approval_instance_in_conn(conn, ctx_admin, 999999) is False

        assert inst_id in wf_svc.list_accessible_instance_ids_for_user_in_conn(conn, ctx_admin, entity_type="ISSUE")
        assert inst_id in wf_svc.list_accessible_instance_ids_for_user_in_conn(conn, ctx_sub, entity_type="ISSUE")
        assert inst_id in wf_svc.list_accessible_instance_ids_for_user_in_conn(conn, ctx_app, entity_type="ISSUE")
        assert inst_id in wf_svc.list_accessible_instance_ids_for_user_in_conn(conn, ctx_del, entity_type="ISSUE")
        assert wf_svc.list_accessible_instance_ids_for_user_in_conn(conn, ctx_out, entity_type="ISSUE") == []
