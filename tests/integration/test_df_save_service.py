"""Integration tests cho GenericSaveService (Task 115 Bước 5)."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table, Text, create_engine, select

import app.db.engine as db_engine
from app.core.context import Ctx, Role
from app.db.metadata import metadata, recon_audit_log
from app.dynamic_form import repository as repo
from app.dynamic_form.models import EntityMeta, FieldMeta
from app.dynamic_form.save_service import load_record_values, save_record


@pytest.fixture()
def save_db(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "df_save.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}", future=True)
    metadata.create_all(engine)

    # Tạo bảng nghiệp vụ mẫu có cả cột CORE và cột EXT_ATTRS
    demo_meta = MetaData()
    Table(
        "DEMO_ITEM",
        demo_meta,
        Column("ID", Integer, primary_key=True, autoincrement=True),
        Column("CODE", String(60), nullable=False, unique=True),
        Column("NAME", String(200), nullable=False),
        Column("EXT_ATTRS", Text, nullable=True),
    )
    demo_meta.create_all(engine)

    monkeypatch.setattr(db_engine, "get_db_engine", lambda db_url=None: engine)
    repo.clear_cache()

    repo.upsert_entity(
        EntityMeta(
            entity_code="DEMO",
            entity_name="Demo Item",
            table_name="DEMO_ITEM",
            pk_column="ID",
            ext_column="EXT_ATTRS",
            menu_code=None,
        ),
        actor="admin",
    )
    fields = [
        FieldMeta(
            entity_code="DEMO",
            field_code="ITEM_CODE",
            label="Mã",
            data_type="TEXT",
            storage="CORE",
            column_name="CODE",
            required=True,
            immutable_on_edit=True,
        ),
        FieldMeta(
            entity_code="DEMO",
            field_code="ITEM_NAME",
            label="Tên",
            data_type="TEXT",
            storage="CORE",
            column_name="NAME",
            required=True,
        ),
        FieldMeta(
            entity_code="DEMO",
            field_code="HAS_NOTE",
            label="Có ghi chú",
            data_type="BOOL",
            storage="EXT",
        ),
        FieldMeta(
            entity_code="DEMO",
            field_code="NOTE",
            label="Ghi chú",
            data_type="TEXT",
            storage="EXT",
            visible_when={"field": "HAS_NOTE", "op": "eq", "value": True},
        ),
        FieldMeta(
            entity_code="DEMO",
            field_code="AMOUNT",
            label="Số tiền",
            data_type="NUMBER",
            storage="EXT",
        ),
    ]
    layout = {
        "tabs": [
            {
                "code": "MAIN",
                "label": "Chung",
                "sections": [
                    {
                        "code": "S1",
                        "label": "Thông tin",
                        "rows": [
                            [{"f": "ITEM_CODE", "span": 6}, {"f": "ITEM_NAME", "span": 6}],
                            [{"f": "HAS_NOTE", "span": 3}, {"f": "NOTE", "span": 9}],
                            [{"f": "AMOUNT", "span": 6}],
                        ],
                    }
                ],
            }
        ]
    }
    repo.save_draft("DEMO", fields, layout, actor="admin")
    repo.publish("DEMO", note="v1", actor="admin")

    yield engine
    repo.clear_cache()
    engine.dispose()


def _admin_ctx() -> Ctx:
    return Ctx(user_id=1, username="admin", full_name="Admin", roles={Role.ADMIN})


def test_insert_update_hidden_immutable_and_injection(save_db) -> None:
    ctx = _admin_ctx()

    # 1. Insert thành công (CORE + EXT)
    res = save_record(
        "DEMO",
        "new",
        None,
        {
            "ITEM_CODE": "D01",
            "ITEM_NAME": "Mục 01'; DROP TABLE DEMO_ITEM;--",
            "HAS_NOTE": True,
            "NOTE": "Ghi chú ban đầu",
            "AMOUNT": "1.250,5",
            "FAKE_COL": "hack",  # không có trong metadata -> bị bỏ qua
        },
        ctx,
    )
    assert res.ok is True
    assert res.record_id is not None

    loaded = load_record_values("DEMO", res.record_id)
    assert loaded["ITEM_CODE"] == "D01"
    assert loaded["ITEM_NAME"] == "Mục 01'; DROP TABLE DEMO_ITEM;--"
    assert loaded["NOTE"] == "Ghi chú ban đầu"
    assert loaded["AMOUNT"] == 1250.5

    # 2. Edit: đổi HAS_NOTE=False (NOTE bị ẩn -> phải giữ nguyên giá trị cũ trong EXT_ATTRS),
    #    cố đổi ITEM_CODE (immutable_on_edit -> server phải bỏ qua)
    res2 = save_record(
        "DEMO",
        "edit",
        res.record_id,
        {
            "ITEM_CODE": "HACKED_CODE",
            "ITEM_NAME": "Mục 01 sửa",
            "HAS_NOTE": False,
            "NOTE": "Bị ghi đè nếu lỗi",
            "AMOUNT": "2000",
        },
        ctx,
    )
    assert res2.ok is True
    loaded2 = load_record_values("DEMO", res.record_id)
    assert loaded2["ITEM_CODE"] == "D01"  # giữ nguyên vì immutable_on_edit
    assert loaded2["ITEM_NAME"] == "Mục 01 sửa"
    assert loaded2["NOTE"] == "Ghi chú ban đầu"  # giữ nguyên vì field ẩn
    assert loaded2["AMOUNT"] == 2000

    # Kiểm tra audit log đã ghi
    with save_db.connect() as conn:
        audits = conn.execute(select(recon_audit_log)).all()
    assert len(audits) >= 2


def test_dry_run_does_not_persist(save_db) -> None:
    ctx = _admin_ctx()
    res = save_record(
        "DEMO",
        "new",
        None,
        {"ITEM_CODE": "DRY1", "ITEM_NAME": "Thử nghiệm", "HAS_NOTE": False, "AMOUNT": "100"},
        ctx,
        dry_run=True,
    )
    assert res.ok is True
    assert res.dry_run_payload is not None
    assert res.dry_run_payload["core"]["CODE"] == "DRY1"
    assert res.dry_run_payload["ext_attrs"]["AMOUNT"] == 100

    with save_db.connect() as conn:
        audits = conn.execute(select(recon_audit_log)).all()
    assert len(audits) == 0
