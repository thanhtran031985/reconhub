"""Integration tests cho Dynamic Form MetaRepository & Versioning (Task 115 Bước 2)."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine, select

import app.db.engine as db_engine
from app.db.metadata import metadata, recon_df_layout
from app.dynamic_form import repository as repo
from app.dynamic_form.models import EntityMeta, FieldMeta


@pytest.fixture()
def df_db(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "df_repo.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}", future=True)
    metadata.create_all(engine)
    monkeypatch.setattr(db_engine, "get_db_engine", lambda db_url=None: engine)
    repo.clear_cache()
    yield engine
    repo.clear_cache()
    engine.dispose()


def _sample_entity() -> EntityMeta:
    return EntityMeta(
        entity_code="LOV",
        entity_name="Thư viện LOV",
        table_name="RECON_RPT_SHARED_LOV",
        pk_column="ID",
        ext_column="EXT_ATTRS",
        menu_code="report_lov",
    )


def _sample_fields() -> list[FieldMeta]:
    return [
        FieldMeta(
            entity_code="LOV",
            field_code="LOV_CODE",
            label="Mã LOV",
            data_type="TEXT",
            storage="CORE",
            column_name="CODE",
            required=True,
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="OWNER_TEAM",
            label="Đơn vị phụ trách",
            data_type="TEXT",
            storage="EXT",
        ),
    ]


def _sample_layout(note: str = "v1") -> dict:
    return {
        "tabs": [
            {
                "code": "MAIN",
                "label": "Thông tin chung",
                "sections": [
                    {
                        "code": "SEC1",
                        "label": "Cơ bản",
                        "rows": [
                            [{"f": "LOV_CODE", "span": 6}, {"f": "OWNER_TEAM", "span": 6}],
                        ],
                    }
                ],
            }
        ],
        "note": note,
    }


def test_draft_publish_archive_rollback_discard_and_cache(df_db) -> None:
    repo.upsert_entity(_sample_entity(), actor="admin")
    entities = repo.list_entities()
    assert len(entities) == 1
    assert entities[0].entity_code == "LOV"

    # Lưu bản nháp
    repo.save_draft(
        entity_code="LOV",
        fields=_sample_fields(),
        layout=_sample_layout("draft-1"),
        actor="admin",
    )
    draft_fields, draft_layout = repo.get_draft("LOV")
    assert len(draft_fields) == 2
    assert draft_layout.version == 0
    assert draft_layout.status == "DRAFT"

    # Chưa publish -> get_published trả None
    assert repo.get_published("LOV") is None

    # Publish v1
    v1 = repo.publish("LOV", note="Phát hành lần 1", actor="admin")
    assert v1 == 1

    pub1 = repo.get_published("LOV")
    assert pub1 is not None
    pub1_fields, pub1_layout = pub1
    assert pub1_layout.version == 1
    assert pub1_layout.status == "PUBLISHED"
    assert len(pub1_fields) == 2

    # Sửa nháp & publish v2 -> v1 phải thành ARCHIVED, chỉ có đúng 1 PUBLISHED
    fields_v2 = _sample_fields()
    fields_v2[1].label = "Nhóm phụ trách v2"
    repo.save_draft("LOV", fields_v2, _sample_layout("draft-2"), actor="admin")
    v2 = repo.publish("LOV", note="Phát hành lần 2", actor="admin")
    assert v2 == 2

    # Cache phải được làm mới sau publish
    pub2 = repo.get_published("LOV")
    assert pub2 is not None
    assert pub2[1].version == 2
    assert pub2[0][1].label == "Nhóm phụ trách v2"

    with df_db.connect() as conn:
        rows = conn.execute(
            select(recon_df_layout.c.VERSION, recon_df_layout.c.STATUS)
            .where(recon_df_layout.c.ENTITY_CODE == "LOV")
            .order_by(recon_df_layout.c.VERSION)
        ).all()
    statuses = {r.VERSION: r.STATUS for r in rows}
    assert statuses == {0: "DRAFT", 1: "ARCHIVED", 2: "PUBLISHED"}

    # Khôi phục v1 vào nháp (không tự publish)
    repo.restore_version_to_draft("LOV", version=1, actor="admin")
    restored_fields, _ = repo.get_draft("LOV")
    assert restored_fields[1].label == "Đơn vị phụ trách"
    assert repo.get_published("LOV")[1].version == 2  # published vẫn là v2

    # Hủy nháp -> nạp lại từ bản PUBLISHED hiện tại (v2)
    repo.discard_draft("LOV", actor="admin")
    discarded_fields, _ = repo.get_draft("LOV")
    assert discarded_fields[1].label == "Nhóm phụ trách v2"
