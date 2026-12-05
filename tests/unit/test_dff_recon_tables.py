"""Unit tests cho tích hợp DFF (Modal + Cột xem nhanh show_in_list) trên 3 trang bảng CẤU HÌNH (Task 117):
1. /templates (TEMPLATE — RECON_TEMPLATE, PK ID)
2. /batches (BATCH_DEF — RECON_BATCH_DEF, PK ID)
3. /data-sources (DATA_SOURCE — RECON_DATA_SOURCE, PK ID, dmc.Table động + bảo mật PASSWORD_ENC)
"""

from __future__ import annotations

import json
from collections.abc import Generator
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import dash
import pytest
from dash.exceptions import PreventUpdate
from sqlalchemy import create_engine, select

from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.context import Ctx, Role
from app.db.metadata import (
    metadata,
    recon_audit_log,
    recon_batch_def,
    recon_data_source,
    recon_rpt_shared_lov,
    recon_template,
    recon_template_version,
    recon_user,
)
from app.dynamic_form import repository as df_repo
from app.dynamic_form.designer_state import place_field
from app.dynamic_form.dff_service import save_record_ext_only
from app.dynamic_form.models import FieldMeta
from app.dynamic_form.seeds import ensure_dff_entity_seed
from app.services.batch_def import get_batch_def, list_batch_defs
from app.services.data_source import list_data_sources
from app.services.perm import clear_perm_cache
from app.services.template import clone_template, list_templates
from app.ui.components.dff_modal import (
    _REGISTERED_ROW_ACTION_KEYS,
    forward_dff_row_action,
    open_dff_modal_view,
)
from app.ui.layout_cache import clear_layout_cache
from tests.conftest import seed_perm_basics


def _to_plain(comp: Any) -> Any:
    if comp is None or isinstance(comp, (str, int, float, bool)):
        return comp
    if isinstance(comp, dict):
        return {str(k): _to_plain(v) for k, v in comp.items()}
    if isinstance(comp, (list, tuple)):
        return [_to_plain(x) for x in comp]
    if hasattr(comp, "to_plotly_json"):
        raw = comp.to_plotly_json()
        props = dict(raw.get("props") or {})
        for k, v in list(props.items()):
            props[k] = _to_plain(v)
        return {"type": raw.get("type"), "props": props}
    return str(comp)


def _dump(comp: Any) -> str:
    return json.dumps(_to_plain(comp), ensure_ascii=False, default=str)


def _find_by_id(node: Any, target_id: Any) -> Any:
    if node is None or isinstance(node, (str, int, float, bool)):
        return None
    if isinstance(node, (list, tuple)):
        for item in node:
            found = _find_by_id(item, target_id)
            if found is not None:
                return found
        return None
    if getattr(node, "id", None) == target_id:
        return node
    children = getattr(node, "children", None)
    if children is not None:
        return _find_by_id(children, target_id)
    return None


def _collect_table_th_texts(node: Any, out: list[str] | None = None) -> list[str]:
    if out is None:
        out = []
    if node is None or isinstance(node, (str, int, float, bool)):
        return out
    if isinstance(node, (list, tuple)):
        for item in node:
            _collect_table_th_texts(item, out)
        return out
    if type(node).__name__ == "TableTh":
        ch = getattr(node, "children", "")
        out.append(str(ch))
        return out
    children = getattr(node, "children", None)
    if children is not None:
        _collect_table_th_texts(children, out)
    return out


def _collect_ids(node: Any, out: list[Any] | None = None) -> list[Any]:
    if out is None:
        out = []
    if node is None or isinstance(node, (str, int, float, bool)):
        return out
    if isinstance(node, (list, tuple)):
        for item in node:
            _collect_ids(item, out)
        return out
    comp_id = getattr(node, "id", None)
    if comp_id is not None:
        out.append(comp_id)
    children = getattr(node, "children", None)
    if children is not None:
        _collect_ids(children, out)
    return out


def _publish_ext_fields(entity_code: str, ext_fields: list[FieldMeta], actor: str = "adm_tbl") -> int:
    ensure_dff_entity_seed(entity_code, actor=actor)
    draft_fields, draft_layout = df_repo.get_draft(entity_code)
    existing_by_code = {f.field_code: f for f in draft_fields}
    for ef in ext_fields:
        existing_by_code[ef.field_code] = ef
    merged_fields = list(existing_by_code.values())
    layout_json = draft_layout.layout_json
    for ef in ext_fields:
        layout_json = place_field(layout_json, ef.field_code, tab_idx=0, sec_idx=0, span=6)
    df_repo.save_draft(entity_code, merged_fields, layout_json, actor=actor)
    published_ver = df_repo.publish(entity_code, note="Publish test", actor=actor)
    return int(published_ver)


@pytest.fixture
def recon_tables_dff_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[dict[str, Any], None, None]:
    db_file = tmp_path / "dff_recon_tables.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    get_settings.cache_clear()
    df_repo.clear_cache()
    clear_perm_cache()
    clear_layout_cache()

    engine = create_engine(db_url)
    metadata.create_all(engine)
    seed_perm_basics(engine)

    for mod in (
        "app.db.engine.get_db_engine",
        "app.db.engine.get_recon_engine",
        "app.services.perm.get_recon_engine",
        "app.services.template.get_recon_engine",
        "app.services.batch_def.get_recon_engine",
        "app.services.data_source.get_recon_engine",
        "app.ui.pages.templates.get_recon_engine",
        "app.ui.pages.batch_defs.get_recon_engine",
        "app.ui.pages.data_sources.get_recon_engine",
    ):
        if mod.endswith("get_db_engine"):
            monkeypatch.setattr(mod, lambda *_a, **_kw: engine)
        else:
            monkeypatch.setattr(mod, lambda: engine)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        adm_id = int(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="adm_tbl",
                    FULL_NAME="Admin Tables",
                    PASSWORD_HASH=hash_password("pass123"),
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    SESSION_VERSION=1,
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            ).inserted_primary_key[0]  # type: ignore[index]
        )
        owner_id = int(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="owner_tbl",
                    FULL_NAME="Owner Tables",
                    PASSWORD_HASH=hash_password("pass123"),
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    SESSION_VERSION=1,
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            ).inserted_primary_key[0]  # type: ignore[index]
        )
        viewer_id = int(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="viewer_tbl",
                    FULL_NAME="Viewer Tables",
                    PASSWORD_HASH=hash_password("pass123"),
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    SESSION_VERSION=1,
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            ).inserted_primary_key[0]  # type: ignore[index]
        )
        seed_perm_basics(
            engine,
            {
                adm_id: ["ADMIN"],
                owner_id: ["TEMPLATE_OWNER"],
                viewer_id: ["VIEWER"],
            },
            conn=conn,
        )

        # Shared LOV phục vụ kiểm tra phân giải nhãn trên cột show_in_list
        conn.execute(
            recon_rpt_shared_lov.insert().values(
                CODE="LOV_DEPT_UNIT",
                NAME="Khối nghiệp vụ",
                LOV_TYPE="STATIC",
                STATIC_JSON=[
                    {"value": "FIN", "label": "Khối Tài chính"},
                    {"value": "OPS", "label": "Khối Vận hành"},
                ],
                CACHE_SECONDS=300,
                MAX_ROWS=5000,
                IS_ACTIVE="Y",
                CREATED_BY="adm_tbl",
                CREATED_AT=now,
                UPDATED_AT=now,
                UPDATED_BY="adm_tbl",
                ROW_VERSION=1,
            )
        )

        ds_id = int(
            conn.execute(
                recon_data_source.insert().values(
                    NAME="ORA_BILLING_PROD",
                    ENV="PROD",
                    PURPOSE="SOURCE",
                    DB_TYPE="ORACLE",
                    HOST="10.20.30.40",
                    PORT=1521,
                    SERVICE_NAME="ORCLPDB",
                    USERNAME="recon_ro",
                    PASSWORD_ENC="gAAAAAB_ULTRA_SECRET_DS_CIPHERTEXT_999",
                    DEFAULT_SCHEMA="BILLING",
                    IS_ACTIVE="Y",
                    IS_CURRENT_METADATA="N",
                    EXT_ATTRS=json.dumps({"SLA_TIER": "PLATINUM", "DEPT_UNIT": "FIN"}, ensure_ascii=False),
                    CREATED_BY="adm_tbl",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            ).inserted_primary_key[0]  # type: ignore[index]
        )

        tmpl_id = int(
            conn.execute(
                recon_template.insert().values(
                    CODE="DTP_BILL_01",
                    NAME="Đối soát Hóa đơn DTP",
                    DESCRIPTION="Template DTP",
                    OWNER="owner_tbl",
                    STATUS="ACTIVE",
                    CURRENT_VERSION=1,
                    EXT_ATTRS=json.dumps(
                        {"DEPT_UNIT": "FIN", "REVIEW_DATE": "2026-12-05"},
                        ensure_ascii=False,
                    ),
                    CREATED_AT=now,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            ).inserted_primary_key[0]  # type: ignore[index]
        )
        conn.execute(
            recon_template_version.insert().values(
                TEMPLATE_ID=tmpl_id,
                VERSION=1,
                STATUS="ACTIVE",
                CONFIG_JSON={
                    "file": {"sheet": "Sheet1", "header_row": 1, "data_start_row": 2},
                    "db_source": {"mode": "TABLE", "table": "T_INV", "params": []},
                    "fields": [],
                    "profiles": [{"code": "P1", "name": "Theo HĐ", "is_default": True}],
                },
                DATA_SOURCE_ID=ds_id,
                DRY_RUN_OK="Y",
                CREATED_BY="owner_tbl",
                CREATED_AT=now,
            )
        )

        bdef_id = int(
            conn.execute(
                recon_batch_def.insert().values(
                    CODE="BATCH_CUOI_THANG",
                    NAME="Bộ đối soát cuối tháng",
                    DESCRIPTION="Chạy định kỳ",
                    STATUS="ACTIVE",
                    MAX_PARALLEL_PER_DS=2,
                    OWNER_ID=owner_id,
                    EXT_ATTRS=json.dumps({"DEPT_UNIT": "OPS", "IS_CRITICAL": "Y"}, ensure_ascii=False),
                    CREATED_BY="owner_tbl",
                    CREATED_AT=now,
                    UPDATED_BY="owner_tbl",
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            ).inserted_primary_key[0]  # type: ignore[index]
        )

    clear_perm_cache()
    yield {
        "engine": engine,
        "admin_ctx": Ctx(user_id=adm_id, username="adm_tbl", full_name="Admin Tables", roles=[Role.ADMIN]),
        "owner_ctx": Ctx(
            user_id=owner_id, username="owner_tbl", full_name="Owner Tables", roles=[Role.TEMPLATE_OWNER]
        ),
        "viewer_ctx": Ctx(user_id=viewer_id, username="viewer_tbl", full_name="Viewer Tables", roles=[Role.VIEWER]),
        "ds_id": ds_id,
        "tmpl_id": tmpl_id,
        "bdef_id": bdef_id,
    }
    df_repo.clear_cache()
    clear_perm_cache()
    clear_layout_cache()
    engine.dispose()


# ---------------------------------------------------------------------------
# 1. /templates (TEMPLATE)
# ---------------------------------------------------------------------------


def test_templates_dff_enrichment_modal_and_swr(
    recon_tables_dff_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.ui.pages.templates as tmpl_page

    admin_ctx = recon_tables_dff_env["admin_ctx"]
    owner_ctx = recon_tables_dff_env["owner_ctx"]
    viewer_ctx = recon_tables_dff_env["viewer_ctx"]
    tmpl_id = recon_tables_dff_env["tmpl_id"]

    # 1. Service trả ext_attrs và clone giữ ext_attrs
    res_list = list_templates(admin_ctx)
    assert res_list.ok and res_list.data
    first = res_list.data[0]
    assert first["id"] == tmpl_id
    assert "DEPT_UNIT" in str(first.get("ext_attrs"))

    cloned = clone_template(owner_ctx, tmpl_id, new_code="DTP_BILL_CLONE", new_name="Bản sao DTP")
    assert cloned.ok

    # Khi chưa publish trường EXT: has_dff=False, ext_cols=[]
    monkeypatch.setattr(tmpl_page, "get_current_ctx", lambda: admin_ctx)
    monkeypatch.setattr("app.ui.components.dff_modal.get_current_ctx", lambda: admin_ctx)
    store_before = tmpl_page.load_templates_data()
    fp_before = store_before["fingerprint"]
    rendered_box_before = tmpl_page.render_templates_content(res_list.data, is_admin=True)
    ready_before = _find_by_id(rendered_box_before, "tmpl-tabulator-ready-data")
    assert ready_before is not None
    assert ready_before.data["items"][0]["has_dff"] is False
    assert ready_before.data["ext_cols"] == []

    # Layout phân biệt Admin (có nút Thiết kế form) vs Owner (không có nút Thiết kế form) & không có ID hậu tố -body
    adm_layout = tmpl_page.layout()
    adm_layout_str = _dump(adm_layout)
    assert "/form-designer?entity=TEMPLATE" in adm_layout_str
    assert "tmpl-dff-open-trigger" in adm_layout_str
    for cid in _collect_ids(adm_layout):
        if isinstance(cid, str):
            assert not cid.endswith("-body"), f"Vi phạm CAND-UI-004: {cid}"

    monkeypatch.setattr(tmpl_page, "get_current_ctx", lambda: owner_ctx)
    owner_layout_str = _dump(tmpl_page.layout())
    assert "/form-designer?entity=TEMPLATE" not in owner_layout_str

    # 2. Publish 2 trường EXT (1 LOV show_in_list=True, 1 DATE show_in_list=True)
    _publish_ext_fields(
        "TEMPLATE",
        [
            FieldMeta(
                entity_code="TEMPLATE",
                field_code="DEPT_UNIT",
                label="Khối phụ trách",
                data_type="LOV",
                storage="EXT",
                lov_code="LOV_DEPT_UNIT",
                show_in_list=True,
            ),
            FieldMeta(
                entity_code="TEMPLATE",
                field_code="REVIEW_DATE",
                label="Ngày rà soát",
                data_type="DATE",
                storage="EXT",
                show_in_list=True,
            ),
        ],
    )

    monkeypatch.setattr(tmpl_page, "get_current_ctx", lambda: admin_ctx)
    # SWR fingerprint phải thay đổi ngay sau khi publish layout mới (không bị kẹt cache cũ)
    store_after_pub = tmpl_page.load_templates_data(cached_data=store_before)
    assert store_after_pub is not dash.no_update
    assert store_after_pub["fingerprint"] != fp_before

    rendered_box_after = tmpl_page.render_templates_content(store_after_pub["items"], is_admin=True)
    ready_after = _find_by_id(rendered_box_after, "tmpl-tabulator-ready-data")
    assert ready_after is not None
    row_after = next(it for it in ready_after.data["items"] if it["id"] == tmpl_id)
    assert row_after["has_dff"] is True
    assert row_after["ext__DEPT_UNIT"] == "Khối Tài chính"
    assert row_after["ext__REVIEW_DATE"] == "05/12/2026"
    assert [c["label"] for c in ready_after.data["ext_cols"]] == ["Khối phụ trách", "Ngày rà soát"]

    # 3. Trigger mở Modal DFF từ dòng Tabulator -> kiểm quyền nút Lưu và lưu cập nhật
    assert "tmpl-row-action-trigger->tmpl-dff-open-trigger" in _REGISTERED_ROW_ACTION_KEYS
    trig_payload = forward_dff_row_action({"action": "dff", "id": tmpl_id, "ts": 123})
    assert trig_payload["record_id"] == tmpl_id

    opened, header, form_comp, save_disabled = open_dff_modal_view(
        trig_payload,
        form_key=tmpl_page.TMPL_DFF_FORM_KEY,
        entity_code="TEMPLATE",
    )
    assert opened is True
    assert save_disabled is False
    assert "DTP_BILL_01" in _dump(header)
    assert "Khối phụ trách" in _dump(form_comp)

    # Viewer mở modal -> nút Lưu bị vô hiệu hóa
    monkeypatch.setattr("app.ui.components.dff_modal.get_current_ctx", lambda: viewer_ctx)
    _, _, _, viewer_disabled = open_dff_modal_view(
        trig_payload,
        form_key=tmpl_page.TMPL_DFF_FORM_KEY,
        entity_code="TEMPLATE",
    )
    assert viewer_disabled is True

    # Lưu giá trị mới bởi Owner -> reload store thấy ngay giá trị mới
    save_res = save_record_ext_only(
        owner_ctx,
        "TEMPLATE",
        tmpl_id,
        {"DEPT_UNIT": "OPS", "REVIEW_DATE": "2026-12-20"},
    )
    assert save_res.ok is True
    monkeypatch.setattr(tmpl_page, "get_current_ctx", lambda: owner_ctx)
    refreshed_store = tmpl_page.refresh_templates_after_dff_save({"ts": 999})
    refreshed_box = tmpl_page.render_templates_content(refreshed_store["items"], is_admin=False)
    ready_refreshed = _find_by_id(refreshed_box, "tmpl-tabulator-ready-data")
    assert ready_refreshed is not None
    row_refreshed = next(it for it in ready_refreshed.data["items"] if it["id"] == tmpl_id)
    assert row_refreshed["ext__DEPT_UNIT"] == "Khối Vận hành"
    assert row_refreshed["ext__REVIEW_DATE"] == "20/12/2026"


# ---------------------------------------------------------------------------
# 2. /batches (BATCH_DEF)
# ---------------------------------------------------------------------------


def test_batches_dff_enrichment_modal_and_refresh(
    recon_tables_dff_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.ui.pages.batch_defs as bdef_page

    admin_ctx = recon_tables_dff_env["admin_ctx"]
    owner_ctx = recon_tables_dff_env["owner_ctx"]
    bdef_id = recon_tables_dff_env["bdef_id"]

    # 1. Service list_batch_defs & get_batch_def trả ext_attrs
    res_list = list_batch_defs(admin_ctx)
    assert res_list.ok and res_list.data
    assert "IS_CRITICAL" in str(res_list.data[0].get("ext_attrs"))
    res_detail = get_batch_def(admin_ctx, bdef_id)
    assert res_detail.ok and res_detail.data
    assert "IS_CRITICAL" in str(res_detail.data.get("ext_attrs"))

    monkeypatch.setattr(bdef_page, "get_current_ctx", lambda: admin_ctx)
    monkeypatch.setattr("app.ui.components.dff_modal.get_current_ctx", lambda: admin_ctx)

    store_before = bdef_page._load_list(None, None)
    adm_layout = bdef_page.layout()
    adm_layout_str = _dump(adm_layout)
    assert "/form-designer?entity=BATCH_DEF" in adm_layout_str
    assert "bdef-row-action-trigger" in adm_layout_str
    assert "bdef-dff-open-trigger" in adm_layout_str
    for cid in _collect_ids(adm_layout):
        if isinstance(cid, str):
            assert not cid.endswith("-body"), f"Vi phạm CAND-UI-004: {cid}"

    monkeypatch.setattr(bdef_page, "get_current_ctx", lambda: owner_ctx)
    owner_layout_str = _dump(bdef_page.layout())
    assert "/form-designer?entity=BATCH_DEF" not in owner_layout_str

    # 2. Publish EXT fields cho BATCH_DEF
    _publish_ext_fields(
        "BATCH_DEF",
        [
            FieldMeta(
                entity_code="BATCH_DEF",
                field_code="DEPT_UNIT",
                label="Đơn vị vận hành",
                data_type="LOV",
                storage="EXT",
                lov_code="LOV_DEPT_UNIT",
                show_in_list=True,
            ),
            FieldMeta(
                entity_code="BATCH_DEF",
                field_code="IS_CRITICAL",
                label="Trọng yếu",
                data_type="BOOL",
                storage="EXT",
                format_json={"bool_pair": "Y_N"},
                show_in_list=True,
            ),
        ],
    )

    monkeypatch.setattr(bdef_page, "get_current_ctx", lambda: admin_ctx)
    store_after_pub = bdef_page._load_list(None, None, cached_data=store_before)
    assert store_after_pub is not dash.no_update

    rendered_box = bdef_page.render_batch_defs_content(store_after_pub["items"], can_write=True)
    ready_bdef = _find_by_id(rendered_box, "bdef-tabulator-ready-data")
    assert ready_bdef is not None
    assert ready_bdef.data["items"][0]["has_dff"] is True
    assert ready_bdef.data["items"][0]["ext__DEPT_UNIT"] == "Khối Vận hành"
    assert ready_bdef.data["items"][0]["ext__IS_CRITICAL"] == "Y"
    assert [c["label"] for c in ready_bdef.data["ext_cols"]] == ["Đơn vị vận hành", "Trọng yếu"]

    # 3. Mở Modal DFF từ bdef-row-action-trigger & lưu cập nhật
    assert "bdef-row-action-trigger->bdef-dff-open-trigger" in _REGISTERED_ROW_ACTION_KEYS
    with pytest.raises(PreventUpdate):
        forward_dff_row_action({"action": "other", "id": bdef_id})

    trig = forward_dff_row_action({"action": "dff", "id": bdef_id, "ts": 456})
    assert trig["record_id"] == bdef_id

    opened, header, form_comp, save_disabled = open_dff_modal_view(
        trig,
        form_key=bdef_page.BDEF_DFF_FORM_KEY,
        entity_code="BATCH_DEF",
    )
    assert opened is True
    assert save_disabled is False
    assert "BATCH_CUOI_THANG" in _dump(header)
    assert "Đơn vị vận hành" in _dump(form_comp)

    save_res = save_record_ext_only(owner_ctx, "BATCH_DEF", bdef_id, {"DEPT_UNIT": "FIN", "IS_CRITICAL": False})
    assert save_res.ok is True
    refreshed = bdef_page.refresh_batches_after_dff_save({"ts": 777})
    refreshed_bdef_box = bdef_page.render_batch_defs_content(refreshed["items"], can_write=True)
    ready_bdef_ref = _find_by_id(refreshed_bdef_box, "bdef-tabulator-ready-data")
    assert ready_bdef_ref is not None
    assert ready_bdef_ref.data["items"][0]["ext__DEPT_UNIT"] == "Khối Tài chính"
    assert ready_bdef_ref.data["items"][0]["ext__IS_CRITICAL"] == "N"


# ---------------------------------------------------------------------------
# 3. /data-sources (DATA_SOURCE — dmc.Table + PASSWORD_ENC redaction)
# ---------------------------------------------------------------------------


def test_data_sources_dff_table_columns_modal_and_secret_safety(
    recon_tables_dff_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.ui.pages.data_sources as ds_page

    engine = recon_tables_dff_env["engine"]
    admin_ctx = recon_tables_dff_env["admin_ctx"]
    owner_ctx = recon_tables_dff_env["owner_ctx"]
    ds_id = recon_tables_dff_env["ds_id"]
    secret_marker = "gAAAAAB_ULTRA_SECRET_DS_CIPHERTEXT_999"

    monkeypatch.setattr(ds_page, "get_current_ctx", lambda: admin_ctx)
    monkeypatch.setattr("app.ui.components.dff_modal.get_current_ctx", lambda: admin_ctx)

    # 1. Service list_data_sources có ext_attrs và TUYỆT ĐỐI không chứa PASSWORD_ENC
    ds_res = list_data_sources(admin_ctx, purpose="SOURCE")
    assert ds_res.ok and ds_res.data
    dumped_service = json.dumps([d.model_dump(mode="json") for d in ds_res.data], ensure_ascii=False)
    assert "SLA_TIER" in dumped_service
    assert secret_marker not in dumped_service
    assert "password_enc" not in dumped_service.lower()

    # Khi chưa publish EXT: bảng dmc.Table không hiện nút ds-dff-btn
    store_before = ds_page.load_sources_data()
    table_before = _dump(ds_page.update_sources_table(store_before))
    assert "ds-dff-btn" not in table_before
    assert secret_marker not in _dump(store_before)

    # Layout Admin có nút Thiết kế form (?entity=DATA_SOURCE) và không có ID -body
    ds_layout = ds_page.layout()
    ds_layout_str = _dump(ds_layout)
    assert "/form-designer?entity=DATA_SOURCE" in ds_layout_str
    assert "ds-dff-open-trigger" in ds_layout_str
    for cid in _collect_ids(ds_layout):
        if isinstance(cid, str):
            assert not cid.endswith("-body"), f"Vi phạm CAND-UI-004: {cid}"

    # 2. Publish 2 trường EXT có show_in_list=True + 1 trường show_in_list=False
    _publish_ext_fields(
        "DATA_SOURCE",
        [
            FieldMeta(
                entity_code="DATA_SOURCE",
                field_code="SLA_TIER",
                label="Mức cam kết SLA",
                data_type="TEXT",
                storage="EXT",
                show_in_list=True,
            ),
            FieldMeta(
                entity_code="DATA_SOURCE",
                field_code="DEPT_UNIT",
                label="Đơn vị quản trị",
                data_type="LOV",
                storage="EXT",
                lov_code="LOV_DEPT_UNIT",
                show_in_list=True,
            ),
            FieldMeta(
                entity_code="DATA_SOURCE",
                field_code="INTERNAL_NOTE",
                label="Ghi chú nội bộ",
                data_type="TEXTAREA",
                storage="EXT",
                show_in_list=False,
            ),
        ],
    )

    store_after = ds_page.load_sources_data()
    assert len(store_after["ext_cols"]) == 3
    assert [c["default_visible"] for c in store_after["ext_cols"]] == [True, True, False]

    table_comp_after = ds_page.update_sources_table(store_after)
    table_after = _dump(table_comp_after)
    th_after = _collect_table_th_texts(table_comp_after)
    assert th_after[-4:] == ["Mức cam kết SLA", "Đơn vị quản trị", "Mở rộng", "Thao tác"]
    assert "Ghi chú nội bộ" not in th_after  # show_in_list=False ẩn mặc định trên cột bảng
    assert "Ẩn/hiện cột (10/11)" in table_after
    assert "PLATINUM" in table_after
    assert "Khối Tài chính" in table_after
    assert "ds-dff-btn" in table_after
    assert secret_marker not in table_after

    # 2b. Kiểm tra ẩn/hiện toàn bộ cột lúc chạy (Ẩn/hiện cột picker + ds-ext-vis-store)
    base_ds_fields = [str(c["field"]) for c in ds_page._BASE_TABLE_COLS]
    fake_picker_trig = SimpleNamespace(
        triggered=[{"prop_id": '{"index": 0, "type": "ds-ext-col-picker"}.value', "value": []}],
        triggered_id={"type": "ds-ext-col-picker", "index": 0},
    )
    monkeypatch.setattr("dash.callback_context", fake_picker_trig)
    monkeypatch.setattr("dash.ctx", fake_picker_trig)
    # Mount với đúng giá trị mặc định đang hiện -> PreventUpdate (không lặp vô hạn)
    with pytest.raises(PreventUpdate):
        ds_page.handle_ds_ext_col_vis_change(
            [[*base_ds_fields, "ext__SLA_TIER", "ext__DEPT_UNIT"]],
            store_after,
            None,
        )

    # Người dùng bật đủ 8 cột chuẩn + cả 3 cột EXT (gồm cả INTERNAL_NOTE có show_in_list=False)
    vis_all = ds_page.handle_ds_ext_col_vis_change(
        [[*base_ds_fields, "ext__SLA_TIER", "ext__DEPT_UNIT", "ext__INTERNAL_NOTE"]],
        store_after,
        None,
    )
    assert vis_all["ext__SLA_TIER"] is True
    assert vis_all["ext__DEPT_UNIT"] is True
    assert vis_all["ext__INTERNAL_NOTE"] is True
    comp_all_3 = ds_page.update_sources_table(store_after, vis_all)
    assert _collect_table_th_texts(comp_all_3)[-5:] == [
        "Mức cam kết SLA",
        "Đơn vị quản trị",
        "Ghi chú nội bộ",
        "Mở rộng",
        "Thao tác",
    ]
    assert "Ẩn/hiện cột (11/11)" in _dump(comp_all_3)

    # Người dùng bỏ chọn toàn bộ -> giữ tối thiểu cột chính 'Tên nguồn' (1/11), ẩn sạch cột EXT, cột 'Mở rộng' vẫn giữ nguyên
    vis_none = ds_page.handle_ds_ext_col_vis_change([[]], store_after, vis_all)
    assert vis_none["name"] is True
    assert vis_none["ext__SLA_TIER"] is False
    assert vis_none["ext__DEPT_UNIT"] is False
    assert vis_none["ext__INTERNAL_NOTE"] is False
    comp_none = ds_page.update_sources_table(store_after, vis_none)
    th_none = _collect_table_th_texts(comp_none)
    assert "Mức cam kết SLA" not in th_none
    assert "Đơn vị quản trị" not in th_none
    assert th_none == ["Tên nguồn", "Mở rộng", "Thao tác"]
    assert "Ẩn/hiện cột (1/11)" in _dump(comp_none)
    assert "ds-dff-btn" in _dump(comp_none)

    # 3. Guard mount-firing (Task 91 D4 / CAND-UI-005): n_clicks=None không mở modal
    fake_mount = SimpleNamespace(
        triggered=[{"prop_id": f'{{"index": {ds_id}, "type": "ds-dff-btn"}}.n_clicks', "value": None}],
        triggered_id={"type": "ds-dff-btn", "index": ds_id},
    )
    monkeypatch.setattr("dash.callback_context", fake_mount)
    monkeypatch.setattr("dash.ctx", fake_mount)
    with pytest.raises(PreventUpdate):
        ds_page.handle_open_ds_dff_modal([None])

    # Click thật -> mở modal DFF, context không chứa PASSWORD_ENC
    fake_click = SimpleNamespace(
        triggered=[{"prop_id": f'{{"index": {ds_id}, "type": "ds-dff-btn"}}.n_clicks', "value": 1}],
        triggered_id={"type": "ds-dff-btn", "index": ds_id},
    )
    monkeypatch.setattr("dash.callback_context", fake_click)
    monkeypatch.setattr("dash.ctx", fake_click)
    trig = ds_page.handle_open_ds_dff_modal([1])
    assert trig["record_id"] == ds_id

    opened, header, form_comp, save_disabled = open_dff_modal_view(
        trig,
        form_key=ds_page.DS_DFF_FORM_KEY,
        entity_code="DATA_SOURCE",
    )
    assert opened is True
    assert save_disabled is False
    assert "ORA_BILLING_PROD" in _dump(header)
    assert "Ghi chú nội bộ" in _dump(form_comp)
    assert secret_marker not in _dump(form_comp)

    # Non-admin không được phép ghi DATA_SOURCE DFF
    denied = save_record_ext_only(owner_ctx, "DATA_SOURCE", ds_id, {"SLA_TIER": "GOLD"})
    assert denied.ok is False

    # Admin lưu thành công -> reload bảng thấy ngay cột mới + PASSWORD_ENC vẫn nguyên vẹn trong DB và không lộ vào Audit
    ok_save = save_record_ext_only(
        admin_ctx,
        "DATA_SOURCE",
        ds_id,
        {"SLA_TIER": "DIAMOND", "DEPT_UNIT": "OPS", "INTERNAL_NOTE": "Ưu tiên cao"},
    )
    assert ok_save.ok is True

    refreshed_store = ds_page.refresh_sources_after_dff_save({"ts": 888})
    refreshed_table = _dump(ds_page.update_sources_table(refreshed_store))
    assert "DIAMOND" in refreshed_table
    assert "Khối Vận hành" in refreshed_table

    with engine.connect() as conn:
        ds_row = conn.execute(select(recon_data_source).where(recon_data_source.c.ID == ds_id)).mappings().one()
        assert ds_row["PASSWORD_ENC"] == secret_marker
        audits = conn.execute(select(recon_audit_log)).mappings().all()
        audits_str = json.dumps([dict(a) for a in audits], ensure_ascii=False, default=str)
        assert secret_marker not in audits_str
        assert "PASSWORD_ENC" not in audits_str


# ---------------------------------------------------------------------------
# 4. Kiểm tra kết nối JS Tabulator (templates_tabulator.js & batches_tabulator.js)
# ---------------------------------------------------------------------------


def test_tabulator_js_files_integrate_recon_tabulator_dff() -> None:
    tmpl_js = Path("app/ui/assets/templates_tabulator.js").read_text(encoding="utf-8")
    assert "ReconTabulatorDFF" in tmpl_js
    assert "buildVisibleColumnDefs" in tmpl_js
    assert "mountColumnPicker" in tmpl_js
    assert "rebuildColumns" in tmpl_js
    assert 'clearVisibilityOverrides("tmpl")' in tmpl_js
    assert "mergeControllerLayout" in tmpl_js
    assert 'f !== "actions" && f !== "dff_open"' in tmpl_js
    assert "dffActionButtonHtml" not in tmpl_js
    assert "dffMenuItem" not in tmpl_js
    assert "self.table.element.isConnected" in tmpl_js

    batch_js = Path("app/ui/assets/batches_tabulator.js").read_text(encoding="utf-8")
    assert "ReconTabulatorDFF" in batch_js
    assert "triggerRowAction" in batch_js
    assert "bdef-row-action-trigger" in batch_js
    assert "buildVisibleColumnDefs" in batch_js
    assert "mountColumnPicker" in batch_js
    assert "rebuildColumns" in batch_js
    assert 'clearVisibilityOverrides("batches")' in batch_js
    assert "mergeControllerLayout" in batch_js
    assert 'f !== "actions" && f !== "dff_open"' in batch_js
    assert "dffActionButtonHtml" not in batch_js
    assert "dffMenuItem" not in batch_js
    assert "self.table.element.isConnected" in batch_js
