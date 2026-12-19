"""Unit tests cho tối ưu hiệu năng trang /ai-playbook (scan nhẹ, projection gọn, gộp nạp đầu, cache quyền)."""

from __future__ import annotations

import ast
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, select

from app.core.auth import hash_password
from app.core.context import Ctx
from app.db.helpers import pk_from_insert
from app.db.metadata import metadata, recon_role, recon_user, recon_user_role
from app.engine.kb_introspector import scan_dash_page_entries, scan_dash_pages
from app.repo import ai_playbook_repo as kb_repo
from app.services import ai_playbook as kb_svc
from app.services import perm as perm_svc
from app.services.menu_sync import sync_from_code
from tests.conftest import seed_perm_basics

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def perf_kb_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    perm_svc.clear_perm_cache()
    kb_svc.invalidate_kb_backfill_cache()

    db_file = tmp_path / "kb_perf_test.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}")
    metadata.create_all(eng)
    sync_from_code(eng)
    seed_perm_basics(eng)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    pw_hash = hash_password("Test@123456")
    with eng.begin() as conn:
        admin_id = pk_from_insert(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="perf_admin",
                    FULL_NAME="Admin Perf",
                    PASSWORD_HASH=pw_hash,
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    SESSION_VERSION=1,
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
        )
        owner_id = pk_from_insert(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="perf_owner",
                    FULL_NAME="Owner Perf",
                    PASSWORD_HASH=pw_hash,
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    SESSION_VERSION=1,
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
        )
        admin_rid = conn.execute(select(recon_role.c.ID).where(recon_role.c.CODE == "ADMIN")).scalar_one()
        owner_rid = conn.execute(select(recon_role.c.ID).where(recon_role.c.CODE == "TEMPLATE_OWNER")).scalar_one()
        conn.execute(recon_user_role.insert().values(USER_ID=admin_id, ROLE_ID=admin_rid, CREATED_AT=now))
        conn.execute(recon_user_role.insert().values(USER_ID=owner_id, ROLE_ID=owner_rid, CREATED_AT=now))

    monkeypatch.setattr("app.services.ai_playbook.get_recon_engine", lambda: eng)
    monkeypatch.setattr("app.services.perm.get_recon_engine", lambda: eng)
    admin = Ctx(user_id=admin_id, username="perf_admin", full_name="Admin Perf", roles=["ADMIN"])
    owner = Ctx(user_id=owner_id, username="perf_owner", full_name="Owner Perf", roles=["TEMPLATE_OWNER"])
    yield {"engine": eng, "admin": admin, "owner": owner}
    perm_svc.clear_perm_cache()
    kb_svc.invalidate_kb_backfill_cache(eng)
    eng.dispose()


def test_scan_dash_page_entries_matches_full_scan_without_ast(monkeypatch: pytest.MonkeyPatch) -> None:
    expected = sorted(
        (p["page_file"], bool(p["is_auth_utility"])) for p in scan_dash_pages(REPO_ROOT)
    )

    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("scan_dash_page_entries không được gọi ast.parse")

    monkeypatch.setattr(ast, "parse", _boom)
    actual = sorted(
        (p["page_file"], bool(p["is_auth_utility"])) for p in scan_dash_page_entries(REPO_ROOT)
    )
    assert actual == expected


def test_lightweight_overview_and_initial_page_data(perf_kb_env: dict[str, Any]) -> None:
    eng = perf_kb_env["engine"]
    admin = perf_kb_env["admin"]
    owner = perf_kb_env["owner"]

    full_res = kb_svc.list_kb_overview(admin)
    assert full_res.ok and isinstance(full_res.data, dict)

    lite_res = kb_svc.list_kb_overview(admin, include_detail_fields=False)
    assert lite_res.ok and isinstance(lite_res.data, dict)
    assert lite_res.data["stats"] == full_res.data["stats"]
    assert lite_res.data["drift"] == full_res.data["drift"]
    assert len(lite_res.data["items"]) == len(full_res.data["items"])
    assert all(it["meta"] == {} and it["prompt_core_md"] == "" for it in lite_res.data["items"])

    # Lọc cũng dùng projection nhẹ và giữ nguyên stats/drift
    filtered_res = kb_svc.list_kb_overview(
        admin, view_mode="BLUEPRINTS", search="AI_PLAYBOOK", include_detail_fields=False
    )
    assert filtered_res.ok and isinstance(filtered_res.data, dict)
    assert filtered_res.data["stats"] == full_res.data["stats"]
    assert filtered_res.data["drift"] == full_res.data["drift"]
    assert all(it["meta"] == {} for it in filtered_res.data["items"])

    # list_project_context_candidates bỏ qua META_JSON của SCREEN_BLUEPRINT
    with eng.connect() as conn:
        candidates = kb_repo.list_project_context_candidates(conn, "RECONHUB")
    bp_candidates = [c for c in candidates if c["category"] == "SCREEN_BLUEPRINT"]
    assert bp_candidates
    assert all(c["meta"] == {} for c in bp_candidates)

    # get_kb_initial_page_data trả trọn bộ dữ liệu khớp với các hàm rời
    init_res = kb_svc.get_kb_initial_page_data(admin)
    assert init_res.ok and isinstance(init_res.data, dict)
    init_data = init_res.data
    assert init_data["stats"] == full_res.data["stats"]
    assert init_data["drift"] == full_res.data["drift"]
    assert init_data["can_edit"] is True
    assert init_data["initial_item"] is not None
    assert init_data["initial_item"]["id"] == init_data["items"][0]["id"]
    assert init_data["initial_prompt"] is not None
    assert init_data["initial_ai_preview"] is not None
    assert isinstance(init_data["initial_screen_context"], dict)

    init_owner = kb_svc.get_kb_initial_page_data(owner)
    assert init_owner.ok and isinstance(init_owner.data, dict)
    assert init_owner.data["can_edit"] is False


def test_perm_role_cache_and_invalidation(
    perf_kb_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    eng = perf_kb_env["engine"]
    admin = perf_kb_env["admin"]
    owner = perf_kb_env["owner"]

    calls = 0
    orig_query = perm_svc._query_active_user_roles

    def _counting_query(conn: Any, user_id: int) -> tuple[bool, bool, set[str]]:
        nonlocal calls
        calls += 1
        return orig_query(conn, user_id)

    monkeypatch.setattr(perm_svc, "_query_active_user_roles", _counting_query)
    perm_svc.clear_perm_cache()

    assert perm_svc.is_admin(admin, engine=eng) is True
    assert perm_svc.is_admin(admin, engine=eng) is True
    assert perm_svc.user_role_codes(admin, engine=eng) == {"ADMIN"}
    assert calls == 1

    assert perm_svc.is_admin(owner, engine=eng) is False
    assert calls == 2

    perm_svc.clear_perm_cache()
    assert perm_svc.is_admin(admin, engine=eng) is True
    assert calls == 3
