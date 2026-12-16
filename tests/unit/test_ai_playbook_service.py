"""Unit tests Bước 4 (Task 999) — Repository, Service & Flask Download Routes cho AI Playbook."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from flask import Flask
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.context import Ctx
from app.core.time import utc_now_naive
from app.db.engine import dispose_db_engines
from app.db.helpers import pk_from_insert
from app.db.metadata import (
    metadata,
    recon_audit_log,
    recon_kb_item_revision,
    recon_role,
    recon_role_menu,
    recon_user,
    recon_user_role,
)
from app.repo import ai_playbook_repo as kb_repo
from app.routes.kb_routes import kb_bp
from app.schemas.ai_playbook import (
    KbBundleExportOptionsDTO,
    KbBundlePayloadDTO,
    KbItemCreateDTO,
    KbItemUpdateDTO,
    KbProjectCreateDTO,
    KbPromoteTierDTO,
    KbPromptCompileRequestDTO,
)
from app.schemas.errors import ErrorCode
from app.services import ai_playbook as kb_svc
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache
from app.ui.menus import ROLE_MENUS_SEED


@pytest.fixture()
def kb_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db_file = tmp_path / "ai_playbook_svc.db"
    url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", url)

    get_settings.cache_clear()
    dispose_db_engines()
    clear_perm_cache()

    eng: Engine = create_engine(url)
    metadata.create_all(eng)
    sync_from_code(eng)

    monkeypatch.setattr("app.db.engine.get_recon_engine", lambda: eng)
    monkeypatch.setattr("app.services.perm.get_recon_engine", lambda: eng)
    monkeypatch.setattr("app.services.ai_playbook.get_recon_engine", lambda: eng)

    now = utc_now_naive()
    with eng.begin() as conn:
        role_ids: dict[str, int] = {}
        for code, name, is_sys in [
            ("ADMIN", "Quản trị viên", "Y"),
            ("TEMPLATE_OWNER", "Chủ template", "N"),
            ("OPERATOR", "Vận hành", "N"),
            ("VIEWER", "Người xem", "N"),
        ]:
            res = conn.execute(
                recon_role.insert().values(
                    CODE=code,
                    NAME=name,
                    IS_SYSTEM=is_sys,
                    IS_ACTIVE="Y",
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_BY="system",
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
            role_ids[code] = pk_from_insert(res)

        for rcode, menus in ROLE_MENUS_SEED.items():
            for mcode in menus:
                conn.execute(
                    recon_role_menu.insert().values(
                        ROLE_ID=role_ids[rcode],
                        MENU_CODE=mcode,
                        GRANTED_BY="system",
                        GRANTED_AT=now,
                    )
                )

        users: dict[str, Ctx] = {}
        for uname, fname, rcode in [
            ("admin_kb", "Quản trị KB", "ADMIN"),
            ("owner_kb", "Chủ template KB", "TEMPLATE_OWNER"),
            ("oper_kb", "Vận hành KB", "OPERATOR"),
        ]:
            u_res = conn.execute(
                recon_user.insert().values(
                    USERNAME=uname,
                    FULL_NAME=fname,
                    EMAIL=f"{uname}@reconhub.local",
                    PASSWORD_HASH="hashed",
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
            uid = pk_from_insert(u_res)
            conn.execute(
                recon_user_role.insert().values(
                    USER_ID=uid,
                    ROLE_ID=role_ids[rcode],
                    ASSIGNED_BY="system",
                    ASSIGNED_AT=now,
                    CREATED_AT=now,
                )
            )
            users[rcode] = Ctx(user_id=uid, username=uname, full_name=fname, roles=[rcode])

    clear_perm_cache()
    try:
        yield {
            "engine": eng,
            "admin": users["ADMIN"],
            "owner": users["TEMPLATE_OWNER"],
            "operator": users["OPERATOR"],
            "tmp_path": tmp_path,
        }
    finally:
        clear_perm_cache()
        eng.dispose()


class TestLazySeedAndFilters:
    def test_lazy_seed_and_overview_filters(self, kb_env: dict[str, Any]) -> None:
        eng: Engine = kb_env["engine"]
        admin: Ctx = kb_env["admin"]
        owner: Ctx = kb_env["owner"]

        res = kb_svc.list_kb_overview(admin)
        assert res.ok, res.message
        data = res.data
        assert data is not None
        assert len(data["projects"]) == 2
        assert {p["code"] for p in data["projects"]} == {"GLOBAL", "RECONHUB"}
        assert len(data["items"]) >= 75
        total_items = len(data["items"])
        assert data["stats"]["total"] == total_items
        assert data["stats"]["blueprints"] + data["stats"]["standards"] == total_items
        assert data["stats"]["blueprints"] == 29
        assert data["stats"]["standards"] >= 48
        assert data["can_edit"] is True
        assert len(data["stack_profiles"]) == 6
        assert len(data["ai_targets"]) == 5
        assert data["drift"]["total_business_pages"] > 0

        # Kiểm tra revision v1 được tạo cho tất cả mục seed
        with eng.connect() as conn:
            rev_count = conn.execute(select(recon_kb_item_revision.c.ID)).all()
            assert len(rev_count) == total_items

        # Kiểm tra đã nạp Tài liệu Sống & Deep Screen Anatomy 5 khối
        by_code = {it["code"]: it for it in data["items"]}
        assert "DOC_RECONHUB_PRD" in by_code
        assert "DOC_RECONHUB_DESIGN_SYSTEM" in by_code
        assert "DOC_SPEC_00_OVERVIEW" in by_code
        assert "LESSON_E2E_001" in by_code
        scr_ai = by_code["SCR_AI_PLAYBOOK"]
        anatomy = (scr_ai.get("meta") or {}).get("deep_anatomy") or {}
        assert set(anatomy.keys()) >= {
            "layout_and_components",
            "interaction_matrix",
            "api_rbac_audit_contract",
            "database_schema",
            "state_machine",
        }

        # Gọi lần 2 không nhân đôi dữ liệu và owner có can_edit = False
        res_owner = kb_svc.list_kb_overview(owner)
        assert res_owner.ok
        assert res_owner.data["stats"]["total"] == total_items
        assert res_owner.data["can_edit"] is False

        # Lọc theo view_mode
        res_bp = kb_svc.list_kb_overview(admin, view_mode="BLUEPRINTS")
        assert res_bp.ok
        assert len(res_bp.data["items"]) == 29
        assert all(it["category"] == "SCREEN_BLUEPRINT" for it in res_bp.data["items"])

        res_std = kb_svc.list_kb_overview(admin, view_mode="STANDARDS")
        assert res_std.ok
        assert len(res_std.data["items"]) == total_items - 29
        assert all(it["category"] != "SCREEN_BLUEPRINT" for it in res_std.data["items"])

        # Lọc theo scope_tier, project_code, category và search
        res_univ = kb_svc.list_kb_overview(admin, scope_tier="UNIVERSAL")
        assert res_univ.ok
        assert all(it["scope_tier"] == "UNIVERSAL" for it in res_univ.data["items"])
        assert len(res_univ.data["items"]) > 0

        res_recon = kb_svc.list_kb_overview(admin, project_code="RECONHUB", search="APPROVAL")
        assert res_recon.ok
        assert any(it["code"] == "SCR_APPROVAL_WORKFLOWS" for it in res_recon.data["items"])

    def test_repo_malformed_json_fallback(self, kb_env: dict[str, Any]) -> None:
        eng: Engine = kb_env["engine"]
        admin: Ctx = kb_env["admin"]
        kb_svc.list_kb_overview(admin)

        with eng.begin() as conn:
            first_item = kb_repo.list_items(conn)[0]
            conn.execute(
                text(
                    "UPDATE RECON_KB_ITEM SET BUSINESS_PITFALLS_JSON = '{bad json', "
                    "META_JSON = '[not a dict]' WHERE ID = :iid"
                ),
                {"iid": first_item["id"]},
            )
            reloaded = kb_repo.get_item_by_id(conn, first_item["id"])
            assert reloaded is not None
            assert reloaded["business_pitfalls"] == []
            assert reloaded["meta"] == {}


class TestCrudVersioningOptimisticLockAndSecrets:
    def test_full_crud_versioning_restore_and_stale_lock(self, kb_env: dict[str, Any]) -> None:
        eng: Engine = kb_env["engine"]
        admin: Ctx = kb_env["admin"]
        kb_svc.list_kb_overview(admin)

        # Tạo dự án mới
        proj_res = kb_svc.create_kb_project(
            admin,
            KbProjectCreateDTO(
                code="WMS_CORE",
                name="Hệ thống Kho WMS",
                tech_stack_summary="React + FastAPI + PostgreSQL",
                description="Dự án mở rộng",
            ),
        )
        assert proj_res.ok, proj_res.message
        assert proj_res.data["code"] == "WMS_CORE"

        dup_proj = kb_svc.create_kb_project(
            admin,
            KbProjectCreateDTO(code="WMS_CORE", name="Trùng mã"),
        )
        assert not dup_proj.ok
        assert dup_proj.code == ErrorCode.CONFLICT

        # Tạo mục tri thức mới
        create_res = kb_svc.create_kb_item(
            admin,
            KbItemCreateDTO(
                code="SCR_WMS_STOCK_IN",
                project_code="WMS_CORE",
                title="Phiếu Nhập Kho v1",
                category="SCREEN_BLUEPRINT",
                scope_tier="PROJECT_LOCAL",
                summary="Quản lý phiếu nhập kho đa lô",
                content_md="Nội dung bản đầu tiên cho phiếu nhập kho.",
                prompt_core_md="Xây dựng màn hình nhập kho cho {{project_name}}.",
                business_pitfalls=[
                    {
                        "title": "Nhập trùng số chứng từ",
                        "severity": "HIGH",
                        "detail": "Tồn kho bị cộng hai lần.",
                        "guard": "Ràng buộc unique theo số chứng từ và khóa lạc quan.",
                    }
                ],
                tech_pitfalls=[
                    {
                        "title": "Render quá nhiều dòng lưới",
                        "severity": "MEDIUM",
                        "detail": "Chậm giao diện khi phiếu có 500 dòng.",
                        "guard": "Dùng bảng ảo hóa.",
                    }
                ],
                meta={"routes": ["/wms/stock-in"], "tables": ["WMS_STOCK_IN"]},
            ),
        )
        assert create_res.ok, create_res.message
        item = create_res.data
        item_id = int(item["id"])
        assert item["item_version"] == 1
        assert item["row_version"] == 1

        # Trùng (project_code, code) -> KB_ITEM_CODE_EXISTS
        dup_item = kb_svc.create_kb_item(
            admin,
            KbItemCreateDTO(
                code="SCR_WMS_STOCK_IN",
                project_code="WMS_CORE",
                title="Bản trùng",
                category="SCREEN_BLUEPRINT",
                scope_tier="PROJECT_LOCAL",
                content_md="Trùng khóa",
            ),
        )
        assert not dup_item.ok
        assert dup_item.code == ErrorCode.KB_ITEM_CODE_EXISTS

        # Cập nhật lên v2
        upd_res = kb_svc.update_kb_item(
            admin,
            item_id,
            KbItemUpdateDTO(
                title="Phiếu Nhập Kho v2",
                content_md="Nội dung bản 2 đã bổ sung quy trình duyệt.",
                prompt_core_md="Prompt v2 nâng cấp cho {{project_name}}.",
                change_note="Bổ sung duyệt 2 bước",
                row_version=1,
            ),
        )
        assert upd_res.ok, upd_res.message
        assert upd_res.data["item_version"] == 2
        assert upd_res.data["row_version"] == 2

        # Khóa lạc quan STALE_DATA khi truyền row_version cũ (1)
        stale_res = kb_svc.update_kb_item(
            admin,
            item_id,
            KbItemUpdateDTO(title="Ghi đè cũ", row_version=1),
        )
        assert not stale_res.ok
        assert stale_res.code == ErrorCode.STALE_DATA

        # Khôi phục về v1 -> tạo v3 với nội dung của v1
        restore_res = kb_svc.restore_kb_item_revision(admin, item_id, 1)
        assert restore_res.ok, restore_res.message
        assert restore_res.data["item_version"] == 3
        assert restore_res.data["title"] == "Phiếu Nhập Kho v1"
        assert restore_res.data["content_md"] == "Nội dung bản đầu tiên cho phiếu nhập kho."
        assert restore_res.data["prompt_core_md"] == "Xây dựng màn hình nhập kho cho {{project_name}}."

        # Khôi phục phiên bản không tồn tại
        bad_rev = kb_svc.restore_kb_item_revision(admin, item_id, 99)
        assert not bad_rev.ok
        assert bad_rev.code == ErrorCode.KB_REVISION_NOT_FOUND

        # Xem chi tiết trả về đủ 3 phiên bản lịch sử
        detail_res = kb_svc.get_kb_item_detail(admin, item_id)
        assert detail_res.ok
        assert [r["item_version"] for r in detail_res.data["revisions"]] == [3, 2, 1]

        # Xóa mục tri thức (xóa sạch item + revisions + ghi Audit)
        del_res = kb_svc.delete_kb_item(admin, item_id)
        assert del_res.ok
        assert del_res.data["deleted"] is True

        with eng.connect() as conn:
            assert kb_repo.get_item_by_id(conn, item_id) is None
            assert kb_repo.list_revisions(conn, item_id) == []
            audits = (
                conn.execute(
                    select(recon_audit_log.c.ACTION)
                    .where(recon_audit_log.c.ENTITY == "KB_ITEM")
                    .where(recon_audit_log.c.ENTITY_ID == str(item_id))
                )
                .scalars()
                .all()
            )
            assert {"CREATE", "UPDATE", "RESTORE_REVISION", "DELETE"} <= set(audits)

    @pytest.mark.parametrize(
        "secret_snippet",
        [
            "key = AKIAIOSFODNN7EXAMPLE",
            "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQE",
            "token = ghp_1234567890abcdefghij1234567890abcd",
            "api_key = sk-proj1234567890abcdefghij123456",
            "password = 'MyRealProdPassword123'",
        ],
    )
    def test_secret_leak_guard_blocks_create_update_and_import(
        self,
        kb_env: dict[str, Any],
        secret_snippet: str,
    ) -> None:
        admin: Ctx = kb_env["admin"]
        kb_svc.list_kb_overview(admin)

        res_create = kb_svc.create_kb_item(
            admin,
            KbItemCreateDTO(
                code="SEC_LEAK_TEST",
                project_code="GLOBAL",
                title="Kiểm tra chặn bí mật",
                category="AGENT_RULE",
                scope_tier="UNIVERSAL",
                content_md=f"Cấu hình mẫu bị lộ: {secret_snippet}",
            ),
        )
        assert not res_create.ok
        assert res_create.code == ErrorCode.VALIDATION_ERROR

        # Tạo bản sạch trước rồi thử chèn bí mật khi update
        ok_create = kb_svc.create_kb_item(
            admin,
            KbItemCreateDTO(
                code="SEC_CLEAN_ITEM",
                project_code="GLOBAL",
                title="Bản sạch",
                category="AGENT_RULE",
                scope_tier="UNIVERSAL",
                content_md="Ví dụ placeholder an toàn: password = '<your_password>'",
            ),
        )
        assert ok_create.ok
        item_id = int(ok_create.data["id"])

        res_upd = kb_svc.update_kb_item(
            admin,
            item_id,
            KbItemUpdateDTO(prompt_core_md=f"Đừng lưu {secret_snippet}", row_version=1),
        )
        assert not res_upd.ok
        assert res_upd.code == ErrorCode.VALIDATION_ERROR

        # Chặn luôn khi import bundle
        res_imp = kb_svc.import_kb_bundle(
            admin,
            KbBundlePayloadDTO(
                source_project="LEAK_PROJ",
                items=[
                    {
                        "code": "LEAK_IMP_01",
                        "project_code": "LEAK_PROJ",
                        "title": "Mục có bí mật",
                        "category": "AGENT_RULE",
                        "scope_tier": "PROJECT_LOCAL",
                        "content_md": f"Chứa bí mật {secret_snippet}",
                    }
                ],
            ),
        )
        assert not res_imp.ok
        assert res_imp.code == ErrorCode.VALIDATION_ERROR


class TestRbacAndPromoteTier:
    def test_rbac_template_owner_read_only_and_operator_blocked(self, kb_env: dict[str, Any]) -> None:
        admin: Ctx = kb_env["admin"]
        owner: Ctx = kb_env["owner"]
        operator: Ctx = kb_env["operator"]

        overview = kb_svc.list_kb_overview(admin)
        assert overview.ok
        sample_id = int(overview.data["items"][0]["id"])

        # OPERATOR không có menu ai_playbook -> FORBIDDEN cả đọc lẫn xuất
        assert kb_svc.list_kb_overview(operator).code == ErrorCode.FORBIDDEN
        assert (
            kb_svc.export_starter_kit_zip(
                operator,
                KbBundleExportOptionsDTO(project_name="Demo", project_code="DEMO"),
            ).code
            == ErrorCode.FORBIDDEN
        )

        # TEMPLATE_OWNER được đọc, biên dịch Prompt, xem trước AI, xuất ZIP & JSON
        assert kb_svc.list_kb_overview(owner).ok
        assert kb_svc.get_kb_item_detail(owner, sample_id).ok
        comp = kb_svc.compile_kb_item_prompt(
            owner,
            KbPromptCompileRequestDTO(
                item_id=sample_id,
                target_stack="nextjs-ts-tailwind",
                variables={"project_name": "PortalV2"},
            ),
        )
        assert comp.ok
        assert "Next.js App Router" in comp.data["prompt_md"]

        prev = kb_svc.preview_kb_item_ai_format(owner, sample_id, "cursor")
        assert prev.ok
        assert prev.data["file_path"].endswith(".mdc")

        exp_zip = kb_svc.export_starter_kit_zip(
            owner,
            KbBundleExportOptionsDTO(project_name="PortalV2", project_code="PORTAL_V2"),
        )
        assert exp_zip.ok
        assert len(exp_zip.data["zip_bytes"]) > 100

        # TEMPLATE_OWNER bị chặn FORBIDDEN trên mọi thao tác ghi
        assert (
            kb_svc.create_kb_project(owner, KbProjectCreateDTO(code="P1", name="P1")).code
            == ErrorCode.FORBIDDEN
        )
        assert (
            kb_svc.create_kb_item(
                owner,
                KbItemCreateDTO(
                    code="OWNER_NEW",
                    project_code="GLOBAL",
                    title="T",
                    category="AGENT_RULE",
                    scope_tier="UNIVERSAL",
                    content_md="Body",
                ),
            ).code
            == ErrorCode.FORBIDDEN
        )
        assert (
            kb_svc.update_kb_item(owner, sample_id, KbItemUpdateDTO(title="Hacked")).code
            == ErrorCode.FORBIDDEN
        )
        assert kb_svc.delete_kb_item(owner, sample_id).code == ErrorCode.FORBIDDEN
        assert (
            kb_svc.promote_kb_item_tier(
                owner, sample_id, KbPromoteTierDTO(target_tier="UNIVERSAL")
            ).code
            == ErrorCode.FORBIDDEN
        )
        assert kb_svc.restore_kb_item_revision(owner, sample_id, 1).code == ErrorCode.FORBIDDEN
        assert kb_svc.sync_from_reconhub_repo(owner).code == ErrorCode.FORBIDDEN
        assert (
            kb_svc.import_kb_bundle(
                owner, KbBundlePayloadDTO(source_project="EXT", items=[])
            ).code
            == ErrorCode.FORBIDDEN
        )

    def test_promote_kb_item_tier_moves_to_global_with_revision_and_audit(
        self, kb_env: dict[str, Any]
    ) -> None:
        eng: Engine = kb_env["engine"]
        admin: Ctx = kb_env["admin"]
        kb_svc.list_kb_overview(admin)

        created = kb_svc.create_kb_item(
            admin,
            KbItemCreateDTO(
                code="LOCAL_PROMOTE_RULE",
                project_code="RECONHUB",
                title="Quy tắc cục bộ cần thăng hạng",
                category="AGENT_RULE",
                scope_tier="PROJECT_LOCAL",
                content_md="Nội dung chuẩn hóa dùng chung được.",
            ),
        )
        assert created.ok
        item_id = int(created.data["id"])

        # Khóa lạc quan sai row_version -> STALE_DATA
        stale_promote = kb_svc.promote_kb_item_tier(
            admin,
            item_id,
            KbPromoteTierDTO(target_tier="UNIVERSAL", row_version=99),
        )
        assert not stale_promote.ok
        assert stale_promote.code == ErrorCode.STALE_DATA

        # Thăng hạng PROJECT_LOCAL -> UNIVERSAL
        promoted = kb_svc.promote_kb_item_tier(
            admin,
            item_id,
            KbPromoteTierDTO(
                target_tier="UNIVERSAL",
                change_note="Áp dụng chung toàn bộ dự án mới",
                row_version=1,
            ),
        )
        assert promoted.ok, promoted.message
        assert promoted.data["scope_tier"] == "UNIVERSAL"
        assert promoted.data["project_code"] == "GLOBAL"
        assert promoted.data["item_version"] == 2
        assert promoted.data["row_version"] == 2

        with eng.connect() as conn:
            revs = kb_repo.list_revisions(conn, item_id)
            assert [r["item_version"] for r in revs] == [2, 1]
            assert "Áp dụng chung" in revs[0]["change_note"]

            audit_actions = (
                conn.execute(
                    select(recon_audit_log.c.ACTION)
                    .where(recon_audit_log.c.ENTITY == "KB_ITEM")
                    .where(recon_audit_log.c.ENTITY_ID == str(item_id))
                )
                .scalars()
                .all()
            )
            assert "PROMOTE_TIER" in audit_actions

        # Kiểm tra chặn trùng mã khi thăng hạng mục khác có cùng CODE
        dup_local = kb_svc.create_kb_item(
            admin,
            KbItemCreateDTO(
                code="LOCAL_PROMOTE_RULE",
                project_code="RECONHUB",
                title="Bản trùng mã ở RECONHUB",
                category="AGENT_RULE",
                scope_tier="PROJECT_LOCAL",
                content_md="Trùng với GLOBAL",
            ),
        )
        assert dup_local.ok
        collision = kb_svc.promote_kb_item_tier(
            admin,
            int(dup_local.data["id"]),
            KbPromoteTierDTO(target_tier="UNIVERSAL", row_version=1),
        )
        assert not collision.ok
        assert collision.code == ErrorCode.KB_ITEM_CODE_EXISTS


class TestSyncAndBundleRoundTrip:
    def test_sync_from_reconhub_repo_preserves_user_edits_and_writes_markdown(
        self, kb_env: dict[str, Any]
    ) -> None:
        eng: Engine = kb_env["engine"]
        admin: Ctx = kb_env["admin"]
        kb_svc.list_kb_overview(admin)

        # Chỉnh sửa Prompt & Cảnh báo lỗi của 1 SCREEN_BLUEPRINT sẵn có
        with eng.connect() as conn:
            bp = kb_repo.get_item_by_project_code(conn, "RECONHUB", "SCR_APPROVAL_WORKFLOWS")
            assert bp is not None
            bp_id = int(bp["id"])
            bp_row_ver = int(bp["row_version"])

        custom_prompt = "PROMPT TÙY CHỈNH CỦA TEAM — TUYỆT ĐỐI KHÔNG BỊ GHI ĐÈ KHI SYNC."
        custom_biz = [
            {
                "title": "Bẫy nghiệp vụ tùy chỉnh thực chiến",
                "severity": "HIGH",
                "detail": "Kiểm tra số tiền âm trước khi trình duyệt.",
                "guard": "Validate > 0 ở tầng Service.",
            }
        ]
        upd = kb_svc.update_kb_item(
            admin,
            bp_id,
            KbItemUpdateDTO(
                prompt_core_md=custom_prompt,
                business_pitfalls=custom_biz,
                row_version=bp_row_ver,
            ),
        )
        assert upd.ok, upd.message

        # Chạy sync từ repo thật (không ghi đĩa vào repo thật)
        sync_res = kb_svc.sync_from_reconhub_repo(admin, write_markdown_tree=False)
        assert sync_res.ok, sync_res.message
        assert sync_res.data["skipped_customized"] >= 1
        assert isinstance(sync_res.data["uncovered_business_pages"], list)

        # Xác nhận prompt & business_pitfalls đã tinh chỉnh vẫn được bảo toàn 100%
        detail = kb_svc.get_kb_item_detail(admin, bp_id)
        assert detail.ok
        assert detail.data["item"]["prompt_core_md"] == custom_prompt
        assert detail.data["item"]["business_pitfalls"] == custom_biz

        # Kiểm tra ghi cây Markdown vào thư mục cô lập trong tmp_path
        fake_root: Path = kb_env["tmp_path"] / "sandbox_repo"
        (fake_root / "app" / "ui" / "pages").mkdir(parents=True, exist_ok=True)
        (fake_root / "app" / "ui" / "pages" / "demo_page.py").write_text(
            'import dash\nMENU_CODE = "demo"\ndash.register_page(__name__, path="/demo", title="Demo")\n',
            encoding="utf-8",
        )
        sync_md = kb_svc.sync_from_reconhub_repo(
            admin, write_markdown_tree=True, repo_root=fake_root
        )
        assert sync_md.ok, sync_md.message
        assert sync_md.data["markdown_files_written"] > 10
        assert (fake_root / "docs" / "ai-playbook" / "README.md").is_file()
        assert (
            fake_root / "docs" / "ai-playbook" / "blueprints" / "SCR_APPROVAL_WORKFLOWS.md"
        ).is_file()

    def test_round_trip_export_zip_mutate_wms_v2_and_import_merge(
        self, kb_env: dict[str, Any]
    ) -> None:
        eng: Engine = kb_env["engine"]
        admin: Ctx = kb_env["admin"]
        kb_svc.list_kb_overview(admin)

        # 1. Xuất Starter Kit ZIP cho dự án mới WMS_V2 kèm 1 Screen Blueprint
        exp = kb_svc.export_starter_kit_zip(
            admin,
            KbBundleExportOptionsDTO(
                project_name="WMS v2",
                project_code="WMS_V2",
                target_stack="nextjs-ts-tailwind",
                db_dialect="PostgreSQL",
                include_tiers=["UNIVERSAL", "STACK_PACK"],
                stack_packs=["python-dash-mantine"],
                include_screen_blueprints=True,
                selected_screen_codes=["SCR_APPROVAL_WORKFLOWS"],
                include_explorer_html=True,
            ),
        )
        assert exp.ok, exp.message
        assert exp.data["filename"] == "wms_v2_starter_kit.zip"

        with zipfile.ZipFile(io.BytesIO(exp.data["zip_bytes"]), mode="r") as zf:
            names = set(zf.namelist())
            assert "AGENTS.md" in names
            assert "CLAUDE.md" in names
            assert ".github/copilot-instructions.md" in names
            assert "kb-explorer.html" in names
            assert "kb-bundle.json" in names
            raw_bundle = json.loads(zf.read("kb-bundle.json").decode("utf-8"))

        # 2. Biến đổi kb-bundle.json sang dự án thứ 2 WMS_V2 và thêm 1 màn hình mới
        mutated_items: list[dict[str, Any]] = []
        for it in raw_bundle["items"]:
            if it["code"] == "SCR_APPROVAL_WORKFLOWS":
                cloned = dict(it)
                cloned["project_code"] = "WMS_V2"
                cloned["title"] = "Luồng duyệt phiếu xuất kho WMS_V2"
                mutated_items.append(cloned)
        mutated_items.append(
            {
                "code": "SCR_WMS_PICKING",
                "project_code": "WMS_V2",
                "title": "Màn hình Soạn hàng Picking WMS_V2",
                "category": "SCREEN_BLUEPRINT",
                "scope_tier": "PROJECT_LOCAL",
                "summary": "Quét mã vạch soạn hàng theo đợt",
                "content_md": "Quy trình soạn hàng đa vị trí kho.",
                "prompt_core_md": "Xây dựng màn Picking cho {{project_name}}.",
                "business_pitfalls": [
                    {
                        "title": "Xuất vượt tồn khả dụng",
                        "severity": "HIGH",
                        "detail": "Tồn kho âm khi 2 đơn cùng giữ chỗ.",
                        "guard": "Khóa tồn dự trữ trong cùng transaction.",
                    }
                ],
                "tech_pitfalls": [],
                "meta": {"routes": ["/wms/picking"]},
            }
        )

        bundle_payload = {
            "schema_version": raw_bundle["schema_version"],
            "exported_at": raw_bundle["exported_at"],
            "source_project": "WMS_V2",
            "projects": [
                {
                    "code": "WMS_V2",
                    "name": "Warehouse Management v2",
                    "tech_stack_summary": "Next.js + PostgreSQL",
                    "description": "Dự án WMS thế hệ 2",
                }
            ],
            "items": mutated_items,
        }

        # 3. Import lần 1: tạo dự án WMS_V2 + chèn 2 mục mới
        imp1 = kb_svc.import_kb_bundle(admin, bundle_payload)
        assert imp1.ok, imp1.message
        assert imp1.data["projects_created"] == 1
        assert imp1.data["inserted"] == 2
        assert imp1.data["updated"] == 0
        assert imp1.data["skipped"] == 0

        # 4. Import lần 2 không đổi nội dung -> skipped = 2
        imp2 = kb_svc.import_kb_bundle(admin, bundle_payload)
        assert imp2.ok
        assert imp2.data["inserted"] == 0
        assert imp2.data["updated"] == 0
        assert imp2.data["skipped"] == 2

        # 5. Sửa nội dung 1 mục rồi import lại -> updated = 1, ITEM_VERSION tăng lên 2 + có revision
        bundle_payload["items"][1]["content_md"] = "Quy trình soạn hàng bổ sung kiểm đếm 2 lớp."
        imp3 = kb_svc.import_kb_bundle(admin, bundle_payload)
        assert imp3.ok
        assert imp3.data["updated"] == 1
        assert imp3.data["skipped"] == 1

        with eng.connect() as conn:
            wms_item = kb_repo.get_item_by_project_code(conn, "WMS_V2", "SCR_WMS_PICKING")
            assert wms_item is not None
            assert wms_item["item_version"] == 2
            revs = kb_repo.list_revisions(conn, int(wms_item["id"]))
            assert [r["item_version"] for r in revs] == [2, 1]

    def test_markdown_mirror_prefixes_non_system_and_colliding_codes(
        self, kb_env: dict[str, Any]
    ) -> None:
        admin: Ctx = kb_env["admin"]
        kb_svc.list_kb_overview(admin)

        proj_res = kb_svc.create_kb_project(
            admin,
            KbProjectCreateDTO(
                code="WMS_V2",
                name="Warehouse Management v2",
                tech_stack_summary="Next.js + Postgres",
            ),
        )
        assert proj_res.ok, proj_res.message

        # Tạo 2 mục có cùng CODE ở 2 dự án khác nhau (RECONHUB vs WMS_V2 và GLOBAL vs RECONHUB)
        bp_wms = kb_svc.create_kb_item(
            admin,
            KbItemCreateDTO(
                code="SCR_APPROVAL_WORKFLOWS",
                project_code="WMS_V2",
                title="Luồng duyệt WMS_V2 trùng CODE với ReconHub",
                category="SCREEN_BLUEPRINT",
                scope_tier="PROJECT_LOCAL",
                content_md="Nội dung riêng của WMS_V2 không được ghi đè ReconHub.",
            ),
        )
        assert bp_wms.ok, bp_wms.message

        std_global = kb_svc.create_kb_item(
            admin,
            KbItemCreateDTO(
                code="SHARED_STANDARD_CODE",
                project_code="GLOBAL",
                title="Chuẩn chung GLOBAL",
                category="AGENT_RULE",
                scope_tier="UNIVERSAL",
                content_md="Bản GLOBAL cho SHARED_STANDARD_CODE.",
            ),
        )
        assert std_global.ok, std_global.message

        std_recon = kb_svc.create_kb_item(
            admin,
            KbItemCreateDTO(
                code="SHARED_STANDARD_CODE",
                project_code="RECONHUB",
                title="Bản mở rộng RECONHUB trùng CODE với GLOBAL",
                category="AGENT_RULE",
                scope_tier="PROJECT_LOCAL",
                content_md="Bản RECONHUB cho SHARED_STANDARD_CODE.",
            ),
        )
        assert std_recon.ok, std_recon.message

        fake_root: Path = kb_env["tmp_path"] / "mirror_collision_repo"
        (fake_root / "app" / "ui" / "pages").mkdir(parents=True, exist_ok=True)
        (fake_root / "app" / "ui" / "pages" / "demo_page.py").write_text(
            'import dash\nMENU_CODE = "demo"\ndash.register_page(__name__, path="/demo", title="Demo")\n',
            encoding="utf-8",
        )
        sync_res = kb_svc.sync_from_reconhub_repo(
            admin, write_markdown_tree=True, repo_root=fake_root
        )
        assert sync_res.ok, sync_res.message

        bp_dir = fake_root / "docs" / "ai-playbook" / "blueprints"
        std_dir = fake_root / "docs" / "ai-playbook" / "standards"

        recon_bp_file = bp_dir / "SCR_APPROVAL_WORKFLOWS.md"
        wms_bp_file = bp_dir / "WMS_V2__SCR_APPROVAL_WORKFLOWS.md"
        assert recon_bp_file.is_file()
        assert wms_bp_file.is_file()
        assert "WMS_V2" in wms_bp_file.read_text(encoding="utf-8")
        assert "RECONHUB" in recon_bp_file.read_text(encoding="utf-8")

        shared_global_file = std_dir / "SHARED_STANDARD_CODE.md"
        shared_recon_file = std_dir / "RECONHUB__SHARED_STANDARD_CODE.md"
        assert shared_global_file.is_file()
        assert shared_recon_file.is_file()
        assert "Bản GLOBAL" in shared_global_file.read_text(encoding="utf-8")
        assert "Bản RECONHUB" in shared_recon_file.read_text(encoding="utf-8")

    def test_sync_from_reconhub_repo_scans_ast_once_and_checks_stale_data(
        self, kb_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        eng: Engine = kb_env["engine"]
        admin: Ctx = kb_env["admin"]
        kb_svc.list_kb_overview(admin)

        from app.engine import kb_seed_catalog

        scan_calls = {"pages": 0, "lessons": 0}
        orig_seed_pages = kb_seed_catalog.scan_dash_pages
        orig_seed_lessons = kb_seed_catalog.scan_ai_memory_lessons

        def _counting_seed_pages(root: Path) -> list[dict[str, Any]]:
            scan_calls["pages"] += 1
            return orig_seed_pages(root)

        def _counting_seed_lessons(root: Path) -> list[dict[str, Any]]:
            scan_calls["lessons"] += 1
            return orig_seed_lessons(root)

        monkeypatch.setattr(kb_seed_catalog, "scan_dash_pages", _counting_seed_pages)
        monkeypatch.setattr(kb_seed_catalog, "scan_ai_memory_lessons", _counting_seed_lessons)

        sync_res = kb_svc.sync_from_reconhub_repo(admin, write_markdown_tree=False)
        assert sync_res.ok, sync_res.message
        # Nhờ tái sử dụng repo_snapshot từ introspect_reconhub_repo, kb_seed_catalog không quét lại AST/lessons
        assert scan_calls["pages"] == 0
        assert scan_calls["lessons"] == 0

        # Kiểm tra _ensure_seeded xử lý đua IntegrityError êm đẹp khi worker khác đã seed
        with monkeypatch.context() as mp:
            mp.setattr(
                kb_svc,
                "ensure_seeded_in_tx",
                lambda *a, **kw: (_ for _ in ()).throw(
                    IntegrityError("INSERT", {}, Exception("dup"))
                ),
            )
            call_count = {"n": 0}

            def _count_after_race(_conn: Any) -> int:
                call_count["n"] += 1
                return 0 if call_count["n"] == 1 else 58

            mp.setattr(kb_repo, "count_items", _count_after_race)
            assert kb_svc._ensure_seeded(eng, actor="worker2") is False

        # Kiểm tra restore_kb_item_revision phát hiện STALE_DATA nếu update_item trả affected == 0
        with eng.connect() as conn:
            sample = kb_repo.get_item_by_project_code(conn, "RECONHUB", "SCR_APPROVAL_WORKFLOWS")
            assert sample is not None
            sample_id = int(sample["id"])
        with monkeypatch.context() as mp:
            mp.setattr(kb_repo, "update_item", lambda *a, **kw: 0)
            stale_restore = kb_svc.restore_kb_item_revision(admin, sample_id, 1)
        assert not stale_restore.ok
        assert stale_restore.code == ErrorCode.STALE_DATA

    def test_backfill_deep_catalog_preserves_custom_edits(self, kb_env: dict[str, Any]) -> None:
        eng: Engine = kb_env["engine"]
        admin: Ctx = kb_env["admin"]
        kb_svc.list_kb_overview(admin)

        # Giả lập DB đã seed từ bản Task 999 cũ: xóa DOC_RECONHUB_PRD & gỡ deep_anatomy,
        # nhưng giữ chỉnh sửa thủ công của người dùng trên SCR_APPROVAL_WORKFLOWS
        with eng.begin() as conn:
            conn.execute(text("DELETE FROM RECON_KB_ITEM WHERE CODE = 'DOC_RECONHUB_PRD'"))
            bp = kb_repo.get_item_by_project_code(conn, "RECONHUB", "SCR_APPROVAL_WORKFLOWS")
            assert bp is not None
            old_meta = dict(bp.get("meta") or {})
            old_meta.pop("deep_anatomy", None)
            kb_repo.update_item(
                conn,
                int(bp["id"]),
                {
                    "META_JSON": old_meta,
                    "PROMPT_CORE_MD": "CUSTOM BACKFILL GUARD PROMPT",
                    "ITEM_VERSION": 2,
                },
            )

        # Khi gọi lại list_kb_overview -> tự động backfill không phá hủy chỉnh sửa
        ov = kb_svc.list_kb_overview(admin)
        assert ov.ok
        by_code = {it["code"]: it for it in ov.data["items"]}
        assert "DOC_RECONHUB_PRD" in by_code
        restored_bp = by_code["SCR_APPROVAL_WORKFLOWS"]
        assert restored_bp["prompt_core_md"] == "CUSTOM BACKFILL GUARD PROMPT"
        assert "deep_anatomy" in (restored_bp.get("meta") or {})


class TestFlaskDownloadRoutes:
    def _make_client(self) -> Any:
        app = Flask(__name__)
        app.secret_key = "test-kb-routes-secret"
        app.register_blueprint(kb_bp)
        return app.test_client()

    def _login(self, client: Any, ctx: Ctx) -> None:
        with client.session_transaction() as sess:
            sess["user_id"] = ctx.user_id
            sess["username"] = ctx.username
            sess["full_name"] = ctx.full_name
            sess["roles"] = list(ctx.roles)

    def test_download_kit_and_bundle_auth_and_zip_integrity(self, kb_env: dict[str, Any]) -> None:
        admin: Ctx = kb_env["admin"]
        owner: Ctx = kb_env["owner"]
        operator: Ctx = kb_env["operator"]

        client = self._make_client()

        # 1. Chưa đăng nhập -> 401
        resp_anon = client.get("/download/ai-playbook-kit?project_name=AnonApp&project_code=ANON_APP")
        assert resp_anon.status_code == 401
        assert client.get("/download/ai-playbook-bundle").status_code == 401

        # 2. OPERATOR không có quyền menu ai_playbook -> 403
        self._login(client, operator)
        resp_op = client.get("/download/ai-playbook-kit?project_name=OpApp&project_code=OP_APP")
        assert resp_op.status_code == 403
        assert client.get("/download/ai-playbook-bundle").status_code == 403

        # 3. TEMPLATE_OWNER tải thành công qua GET
        self._login(client, owner)
        resp_get = client.get(
            "/download/ai-playbook-kit"
            "?project_name=RetailHub&project_code=RETAIL_HUB"
            "&target_stack=react-fastapi-postgres&db_dialect=PostgreSQL"
            "&tiers=UNIVERSAL,STACK_PACK&ai_targets=antigravity,claude,cursor,copilot,windsurf"
            "&include_blueprints=true&screen_codes=SCR_APPROVAL_WORKFLOWS&include_explorer=true"
        )
        assert resp_get.status_code == 200
        assert resp_get.mimetype == "application/zip"
        assert "retail_hub_starter_kit.zip" in resp_get.headers.get("Content-Disposition", "")
        assert resp_get.headers.get("Cache-Control") == "no-store"

        with zipfile.ZipFile(io.BytesIO(resp_get.data), mode="r") as zf:
            names = set(zf.namelist())
            assert "AGENTS.md" in names
            assert "CLAUDE.md" in names
            assert ".github/copilot-instructions.md" in names
            assert any(n.startswith(".cursor/rules/") and n.endswith(".mdc") for n in names)
            assert "kb-explorer.html" in names
            assert "kb-bundle.json" in names

        # 4. ADMIN tải thành công qua POST JSON + tải kb-bundle.json
        self._login(client, admin)
        resp_post = client.post(
            "/download/ai-playbook-kit",
            json={
                "project_name": "FinCore",
                "project_code": "FIN_CORE",
                "target_stack": "angular-dotnet-sqlserver",
                "db_dialect": "SQL Server",
                "tiers": ["UNIVERSAL"],
                "ai_targets": ["antigravity", "cursor"],
                "include_blueprints": False,
                "include_explorer": True,
            },
        )
        assert resp_post.status_code == 200
        assert "fin_core_starter_kit.zip" in resp_post.headers.get("Content-Disposition", "")
        with zipfile.ZipFile(io.BytesIO(resp_post.data), mode="r") as zf:
            assert "AGENTS.md" in zf.namelist()
            assert "kb-explorer.html" in zf.namelist()

        resp_bundle = client.get("/download/ai-playbook-bundle")
        assert resp_bundle.status_code == 200
        assert resp_bundle.mimetype == "application/json"
        bundle_data = json.loads(resp_bundle.data.decode("utf-8"))
        validated = KbBundlePayloadDTO.model_validate(bundle_data)
        assert len(validated.items) >= 75
        assert len(validated.projects) == 2

        # 5. Tải Chế độ 2: SYSTEM_BLUEPRINT (Full System Blueprint cho chuyển đổi AI/Stack)
        resp_sys = client.get(
            "/download/ai-playbook-kit"
            "?export_mode=SYSTEM_BLUEPRINT"
            "&project_name=ReconHubPort&project_code=RECONHUB_PORT"
            "&target_stack=nextjs-ts-tailwind&db_dialect=PostgreSQL"
            "&tiers=UNIVERSAL,STACK_PACK&ai_targets=antigravity,claude,cursor"
            "&include_blueprints=true&include_explorer=true"
        )
        assert resp_sys.status_code == 200
        assert "reconhub_port_system_blueprint.zip" in resp_sys.headers.get("Content-Disposition", "")
        with zipfile.ZipFile(io.BytesIO(resp_sys.data), mode="r") as zf_sys:
            sys_names = set(zf_sys.namelist())
            assert "docs/PRD.md" in sys_names
            assert "docs/DESIGN_SYSTEM.md" in sys_names
            assert "system-blueprint/DATABASE_SCHEMA.md" in sys_names
            assert "system-blueprint/SCREEN_INTERACTION_MAP.md" in sys_names
            assert "README_SYSTEM_BLUEPRINT.md" in sys_names
            assert "screen-blueprints/SCR_AI_PLAYBOOK.md" in sys_names
            assert "Giải phẫu Màn hình Sâu" in zf_sys.read("screen-blueprints/SCR_AI_PLAYBOOK.md").decode("utf-8")

    def test_download_kit_invalid_project_code_returns_400_without_500(
        self, kb_env: dict[str, Any]
    ) -> None:
        admin: Ctx = kb_env["admin"]
        client = self._make_client()
        self._login(client, admin)

        resp = client.get("/download/ai-playbook-kit?project_code=BAD!CODE")
        assert resp.status_code == 400
        body = resp.get_json()
        assert body["ok"] is False
        assert body["code"] == ErrorCode.VALIDATION_ERROR
        assert isinstance(body["details"], list) and len(body["details"]) >= 1

        # Chế độ đóng gói không hợp lệ -> 400 sạch
        resp_mode = client.get("/download/ai-playbook-kit?export_mode=INVALID_MODE")
        assert resp_mode.status_code == 400
        body_mode = resp_mode.get_json()
        assert body_mode["ok"] is False
        assert body_mode["code"] == ErrorCode.VALIDATION_ERROR

        # Lọc theo screen_codes trong SYSTEM_BLUEPRINT chỉ xuất đúng màn hình đã chọn
        resp_filtered = client.get(
            "/download/ai-playbook-kit"
            "?export_mode=SYSTEM_BLUEPRINT"
            "&project_name=ReconHubPort&project_code=RECONHUB_PORT"
            "&screen_codes=SCR_AI_PLAYBOOK&ai_targets=antigravity"
        )
        assert resp_filtered.status_code == 200
        with zipfile.ZipFile(io.BytesIO(resp_filtered.data), mode="r") as zf_f:
            bp_files = sorted(n for n in zf_f.namelist() if n.startswith("screen-blueprints/"))
            assert bp_files == ["screen-blueprints/SCR_AI_PLAYBOOK.md"]

    def test_deleted_living_doc_not_resurrected_by_list_overview(
        self, kb_env: dict[str, Any]
    ) -> None:
        admin: Ctx = kb_env["admin"]
        ov_initial = kb_svc.list_kb_overview(admin)
        assert ov_initial.ok
        prd_item = next(it for it in ov_initial.data["items"] if it["code"] == "DOC_RECONHUB_PRD")

        del_res = kb_svc.delete_kb_item(admin, int(prd_item["id"]))
        assert del_res.ok

        ov_after = kb_svc.list_kb_overview(admin)
        assert ov_after.ok
        codes_after = {it["code"] for it in ov_after.data["items"]}
        assert "DOC_RECONHUB_PRD" not in codes_after

        # Lọc theo search/category vẫn giữ stats & drift nhất quán với tổng bản ghi đang bật
        ov_bp = kb_svc.list_kb_overview(admin, view_mode="BLUEPRINTS", search="APPROVAL")
        assert ov_bp.ok
        assert ov_bp.data["stats"]["blueprints"] == 29
        assert ov_bp.data["stats"]["total"] == ov_after.data["stats"]["total"]

    def test_get_kb_screen_context_and_screenshot_route(
        self, kb_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        admin: Ctx = kb_env["admin"]
        operator: Ctx = kb_env["operator"]
        eng: Engine = kb_env["engine"]
        kb_svc.list_kb_overview(admin)

        with eng.begin() as conn:
            bp = kb_repo.get_item_by_project_code(conn, "RECONHUB", "SCR_APPROVAL_WORKFLOWS")
            assert bp is not None
            bp_id = int(bp["id"])
            bp_meta = dict(bp.get("meta") or {})
            bp_meta["screenshots"] = [
                {
                    "screen_code": "SCR_APPROVAL_WORKFLOWS",
                    "rel_path": "SCR_APPROVAL_WORKFLOWS/main.png",
                    "filename": "main.png",
                    "kind": "SCREEN",
                    "title": "Main View",
                }
            ]
            kb_repo.update_item(conn, bp_id, {"META_JSON": bp_meta})

        fake_root: Path = kb_env["tmp_path"] / "shots_repo"
        shot_dir = fake_root / "docs" / "ai-playbook" / "screenshots" / "SCR_APPROVAL_WORKFLOWS"
        shot_dir.mkdir(parents=True, exist_ok=True)
        png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRtest-png"
        (shot_dir / "main.png").write_bytes(png_bytes)
        monkeypatch.setattr(kb_svc, "_DEFAULT_REPO_ROOT", fake_root)

        # Operator không có quyền ai_playbook -> FORBIDDEN
        op_ctx = kb_svc.get_kb_screen_context(operator, bp_id)
        assert not op_ctx.ok
        assert op_ctx.code in (ErrorCode.FORBIDDEN, ErrorCode.MENU_HIDDEN, ErrorCode.MENU_REMOVED)

        # Admin lấy screen context thành công
        ctx_res = kb_svc.get_kb_screen_context(admin, bp_id)
        assert ctx_res.ok, ctx_res.message
        assert ctx_res.data["code"] == "SCR_APPROVAL_WORKFLOWS"
        doc_roles = {d.get("doc_role") for d in ctx_res.data["project_docs"]}
        assert "PRD" in doc_roles
        assert "DESIGN_SYSTEM" in doc_roles
        assert len(ctx_res.data["screenshots"]) == 1
        assert ctx_res.data["screenshots"][0]["url"] == "/download/kb-screenshot/SCR_APPROVAL_WORKFLOWS/main.png"
        if ctx_res.data["related_tasks"]:
            first_task = ctx_res.data["related_tasks"][0]
            assert "task_files" in first_task
            assert "task_md" in first_task["task_files"]

        # Item không tồn tại -> NOT_FOUND
        missing_res = kb_svc.get_kb_screen_context(admin, 9999999)
        assert not missing_res.ok
        assert missing_res.code == ErrorCode.NOT_FOUND

        # Test Flask route /download/kb-screenshot/<screen_code>/<filename>
        client = self._make_client()

        # 401 chưa đăng nhập
        assert client.get("/download/kb-screenshot/SCR_APPROVAL_WORKFLOWS/main.png").status_code == 401

        # 403 không có quyền
        self._login(client, operator)
        assert client.get("/download/kb-screenshot/SCR_APPROVAL_WORKFLOWS/main.png").status_code == 403

        # 400 path traversal / tên file không hợp lệ
        self._login(client, admin)
        assert client.get("/download/kb-screenshot/..etc/main.png").status_code == 400
        assert client.get("/download/kb-screenshot/SCR_APPROVAL_WORKFLOWS/main.txt").status_code == 400

        # 404 không tồn tại
        assert client.get("/download/kb-screenshot/SCR_APPROVAL_WORKFLOWS/missing.png").status_code == 404

        # 200 trả PNG + Cache-Control private
        ok_resp = client.get("/download/kb-screenshot/SCR_APPROVAL_WORKFLOWS/main.png")
        assert ok_resp.status_code == 200
        assert ok_resp.mimetype == "image/png"
        assert ok_resp.data == png_bytes
        assert "private" in (ok_resp.headers.get("Cache-Control") or "")

    def test_all_29_blueprints_have_real_screenshots_and_bundle_new_project_isolation(
        self, kb_env: dict[str, Any]
    ) -> None:
        admin: Ctx = kb_env["admin"]
        ov = kb_svc.list_kb_overview(admin, view_mode="BLUEPRINTS")
        assert ov.ok
        bps = ov.data["items"]
        assert len(bps) == 29
        for bp in bps:
            ctx_res = kb_svc.get_kb_screen_context(admin, int(bp["id"]))
            assert ctx_res.ok
            assert len(ctx_res.data["screenshots"]) >= 1, f"Blueprint {bp['code']} bị thiếu ảnh Thư viện Screenshot"

        # /download/ai-playbook-bundle ở chế độ NEW_PROJECT tuyệt đối không rò rỉ dữ liệu nội bộ RECONHUB
        client = self._make_client()
        self._login(client, admin)
        resp_new = client.get("/download/ai-playbook-bundle?export_mode=NEW_PROJECT&tiers=UNIVERSAL")
        assert resp_new.status_code == 200
        payload = resp_new.get_json()
        assert payload is not None
        exported_items = payload.get("items") or []
        assert len(exported_items) > 0
        assert all(it.get("scope_tier") == "UNIVERSAL" for it in exported_items)
        assert not any(it.get("project_code") == "RECONHUB" for it in exported_items)
