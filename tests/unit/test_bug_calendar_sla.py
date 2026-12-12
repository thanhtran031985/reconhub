"""Unit tests Bước 1 (Task 1009) — Lịch tháng 7 cột (T2..CN), Đếm tháng không trùng, ACL & SLA Worker idempotent."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, select

from app.core.context import Ctx, Role
from app.core.time import utc_now_naive
from app.db.metadata import (
    metadata,
    recon_app_setting,
    recon_notification,
    recon_role,
    recon_user,
    recon_user_role,
)
from app.schemas.ops_incident import OpsSupportTicketCreateDTO


@pytest.fixture()
def cal_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db_path = tmp_path / "cal_sla.db"
    eng = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})
    metadata.create_all(eng)
    now = utc_now_naive()

    with eng.begin() as conn:
        for uid, uname, fname in (
            (1, "admin", "Quản trị viên"),
            (2, "op1", "Operator 1"),
            (3, "lead", "Team Lead"),
            (4, "outsider", "User Khác"),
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
        for rid, code, name in ((1, "ADMIN", "Admin"), (2, "OPERATOR", "Operator")):
            conn.execute(
                recon_role.insert().values(
                    ID=rid,
                    CODE=code,
                    NAME=name,
                    IS_SYSTEM="Y",
                    IS_ACTIVE="Y",
                    CREATED_BY="sys",
                    CREATED_AT=now,
                    UPDATED_BY="sys",
                    UPDATED_AT=now,
                )
            )
        conn.execute(recon_user_role.insert().values(USER_ID=1, ROLE_ID=1, ASSIGNED_BY="sys", CREATED_AT=now))
        for uid in (2, 3, 4):
            conn.execute(recon_user_role.insert().values(USER_ID=uid, ROLE_ID=2, ASSIGNED_BY="sys", CREATED_AT=now))
        from app.services.lookup import ensure_default_lookup_data

        ensure_default_lookup_data(conn)

    import app.db.engine as db_engine
    import app.services.lookup as lookup_svc
    import app.services.ops_incident as ops_svc
    import app.services.perm as perm_svc

    perm_svc.clear_perm_cache()
    monkeypatch.setattr(db_engine, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(ops_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(lookup_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(perm_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(perm_svc, "effective_menus", lambda ctx, engine=None: {"ops_incidents", "my_incidents"})

    return {
        "engine": eng,
        "admin": Ctx(user_id=1, username="admin", full_name="Quản trị viên", roles=[Role.ADMIN]),
        "op1": Ctx(user_id=2, username="op1", full_name="Operator 1", roles=[Role.OPERATOR]),
        "lead": Ctx(user_id=3, username="lead", full_name="Team Lead", roles=[Role.OPERATOR]),
        "outsider": Ctx(user_id=4, username="outsider", full_name="User Khác", roles=[Role.OPERATOR]),
    }


def test_tc28_calendar_grid_six_weeks_and_leap_february() -> None:
    from app.engine.bug_calendar import build_month_grid

    # Tháng 2/2024 là năm nhuận -> 29 ngày, bắt đầu T5 (index 3)
    feb_2024 = build_month_grid(2024, 2)
    feb_days = [c["day"] for w in feb_2024["weeks"] for c in w if c["in_month"]]
    assert len(feb_days) == 29
    assert feb_days[-1] == 29
    assert feb_2024["weeks"][0][0]["date"] == date(2024, 1, 29)  # T2 tuần đầu tiên

    # Tháng 8/2026: ngày 1 rơi vào T7 (weekday=5), 31 ngày -> cần 6 tuần = 42 ô
    aug_2026 = build_month_grid(2026, 8)
    assert len(aug_2026["weeks"]) == 6
    assert sum(len(w) for w in aug_2026["weeks"]) == 42
    aug_days = [c["day"] for w in aug_2026["weeks"] for c in w if c["in_month"]]
    assert aug_days == list(range(1, 32))


def test_tc17_tc18_tc19_calendar_badges_dedup_count_and_acl(cal_env: dict[str, Any]) -> None:
    from app.services.ops_incident import create_assigned_bug_or_task, get_bug_calendar_month

    # TC17: start != due trong tháng 2026-08
    r1 = create_assigned_bug_or_task(
        cal_env["admin"],
        OpsSupportTicketCreateDTO(
            title="Bug tách 2 ngày",
            description="Start 10, Due 15",
            ticket_kind="TASK",
            priority="P2",
            team_code="BACKEND",
            assignee_user_id=2,
            approver_user_id=3,
            start_date=date(2026, 8, 10),
            due_date=date(2026, 8, 15),
        ),
    )
    assert r1.ok

    # TC18: start == due -> ĐÚNG 1 badge SAME_DAY
    r2 = create_assigned_bug_or_task(
        cal_env["admin"],
        OpsSupportTicketCreateDTO(
            title="Bug trong ngày",
            description="Start = Due = 20",
            ticket_kind="TASK",
            priority="P1",
            team_code="UI",
            assignee_user_id=2,
            approver_user_id=3,
            start_date=date(2026, 8, 20),
            due_date=date(2026, 8, 20),
        ),
    )
    assert r2.ok

    cal_op = get_bug_calendar_month(cal_env["op1"], year=2026, month=8)
    assert cal_op.ok
    events_by_day = cal_op.data["events_by_date"]
    assert [e["kind"] for e in events_by_day["2026-08-10"]] == ["START"]
    assert [e["kind"] for e in events_by_day["2026-08-15"]] == ["DUE"]
    assert [e["kind"] for e in events_by_day["2026-08-20"]] == ["SAME_DAY"]
    assert len(events_by_day["2026-08-20"]) == 1

    # Card thống kê tháng: có 2 task dù tạo 3 badge -> tổng đếm đúng 2, KHÔNG đếm trùng
    stats = cal_op.data["status_counts"]
    assert stats["ALL"] == 2
    assert stats["TRIAGED"] == 2

    # TC19: User outsider không liên quan 2 TASK này -> Lịch tháng trả rỗng!
    cal_out = get_bug_calendar_month(cal_env["outsider"], year=2026, month=8)
    assert cal_out.ok
    assert cal_out.data["status_counts"]["ALL"] == 0
    assert cal_out.data["events_by_date"] == {}


def test_sla_worker_due_soon_overdue_setting_and_idempotency(cal_env: dict[str, Any]) -> None:
    from app.services.ops_incident import create_assigned_bug_or_task, process_due_bug_slas

    eng = cal_env["engine"]
    today = date(2026, 12, 12)
    # Cấu hình cửa sổ nhắc trước hạn = 3 ngày qua RECON_APP_SETTING (không hardcode 2!)
    with eng.begin() as conn:
        conn.execute(
            recon_app_setting.insert().values(
                KEY="ops_bug_reminder_days_before",
                VALUE="3",
                UPDATED_BY="admin",
                UPDATED_AT=utc_now_naive(),
            )
        )

    # Bug 1: DUE_DATE = today + 3 -> trúng ngưỡng nhắc 3 ngày (DUE_SOON)
    b1 = create_assigned_bug_or_task(
        cal_env["admin"],
        OpsSupportTicketCreateDTO(
            title="Bug sắp đến hạn SLA",
            description="Due +3 ngày",
            ticket_kind="BUG",
            priority="P1",
            team_code="BACKEND",
            assignee_user_id=2,
            approver_user_id=3,
            start_date=today - timedelta(days=1),
            due_date=today + timedelta(days=3),
        ),
    )
    # Bug 2: DUE_DATE = today - 1 -> quá hạn (OVERDUE)
    b2 = create_assigned_bug_or_task(
        cal_env["admin"],
        OpsSupportTicketCreateDTO(
            title="Bug quá hạn SLA",
            description="Due hôm qua",
            ticket_kind="BUG",
            priority="P1",
            team_code="UI",
            assignee_user_id=2,
            approver_user_id=3,
            start_date=today - timedelta(days=5),
            due_date=today - timedelta(days=1),
        ),
    )
    assert b1.ok and b2.ok

    # Chạy Worker SLA lần 1 trong ngày
    s1 = process_due_bug_slas("worker-1", engine=eng, as_of_date=today)
    assert s1["reminded"] >= 1
    assert s1["overdue"] >= 1

    with eng.connect() as conn:
        notifs_1 = conn.execute(select(recon_notification)).mappings().all()
    types_1 = [r["TYPE"] for r in notifs_1]
    assert "OPS_BUG_DUE_SOON" in types_1
    assert "OPS_BUG_OVERDUE" in types_1
    count_after_run1 = len(notifs_1)

    # Chạy Worker SLA lần 2 TRONG CÙNG NGÀY VN -> KHÔNG BẮN TRÙNG
    s2 = process_due_bug_slas("worker-1", engine=eng, as_of_date=today)
    assert s2["reminded"] == 0
    assert s2["overdue"] == 0
    with eng.connect() as conn:
        notifs_2 = conn.execute(select(recon_notification)).mappings().all()
    assert len(notifs_2) == count_after_run1
