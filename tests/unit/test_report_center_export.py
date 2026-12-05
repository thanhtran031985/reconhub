"""Tests-first task 110: export danh sách Model Center / Report Studio Center.

Service mới: app/services/report_center_export.py
Engine mới:  app/engine/report_center_export.py (build_*_list_excel/docx/pdf)
Theo đúng mẫu template_export_import.py / template_export.py.
"""

from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import openpyxl
import pytest
from sqlalchemy import create_engine, text

from app.core.context import Ctx, Role
from app.db.metadata import metadata, recon_data_source
from tests.conftest import seed_perm_basics


def _admin() -> Ctx:
    return Ctx(user_id=1, username="admin", full_name="Admin", roles=[Role.ADMIN])


def _owner() -> Ctx:
    return Ctx(user_id=2, username="owner", full_name="Owner", roles=[Role.TEMPLATE_OWNER])


def _viewer() -> Ctx:
    return Ctx(user_id=3, username="viewer", full_name="Viewer", roles=[Role.VIEWER])


MODEL_ROWS = [
    {
        "code": "FIN_SALES",
        "name": "Mô hình doanh thu",
        "ds_label": "ORACLE_FIN_DEV (DEV)",
        "counts_label": "1F / 2D / 1R",
        "version_label": "v1 (Active)",
        "status_label": "Đang phát hành",
        "updated_label": "01/12/2026 10:00",
    },
    {
        "code": "ACC_INV",
        "name": "Mô hình hóa đơn",
        "ds_label": "ORACLE_FIN_DEV (DEV)",
        "counts_label": "1F / 1D / 0R",
        "version_label": "v1 (Draft)",
        "status_label": "Bản nháp",
        "updated_label": "01/12/2026 09:00",
    },
]

REPORT_ROWS = [
    {
        "code": "RPT_SALES",
        "name": "Báo cáo doanh thu",
        "model_code": "M_SALES",
        "version_label": "v1",
        "visual_count": 3,
        "status_label": "Bản nháp",
    },
    {
        "code": "RPT_INV",
        "name": "Báo cáo hóa đơn",
        "model_code": "M_INV",
        "version_label": "v2",
        "visual_count": 1,
        "status_label": "Đang phát hành",
    },
]


def _xlsx_codes(content: bytes, col: int = 2) -> list[str]:
    wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
    ws = wb.active
    assert ws is not None
    return [str(ws.cell(row=r, column=col).value or "") for r in range(1, ws.max_row + 1)]


def _xlsx_title(content: bytes) -> str:
    wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
    ws = wb.active
    assert ws is not None
    return str(ws.cell(row=1, column=1).value or "")


def _docx_text(content: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(content), "r") as z:
        assert "word/document.xml" in z.namelist()
        return z.read("word/document.xml").decode("utf-8")


# --- Builders: models -------------------------------------------------------


def test_build_models_list_excel() -> None:
    from app.engine.report_center_export import build_models_list_excel

    content = build_models_list_excel(MODEL_ROWS, exported_by="owner")
    assert len(content) > 0
    assert "DANH SÁCH MÔ HÌNH BÁO CÁO" in _xlsx_title(content)
    values = _xlsx_codes(content)
    assert "FIN_SALES" in values
    assert "ACC_INV" in values


def test_build_models_list_excel_empty() -> None:
    from app.engine.report_center_export import build_models_list_excel

    content = build_models_list_excel([], exported_by="owner")
    values = _xlsx_codes(content, col=3)
    assert "Chưa có mô hình nào" in " ".join(values)


def test_build_models_list_docx() -> None:
    from app.engine.report_center_export import build_models_list_docx

    content = build_models_list_docx(MODEL_ROWS, exported_by="owner")
    assert len(content) > 0
    doc_xml = _docx_text(content)
    assert "FIN_SALES" in doc_xml
    assert "DANH SÁCH MÔ HÌNH BÁO CÁO" in doc_xml


def test_build_models_list_pdf() -> None:
    from app.engine.report_center_export import build_models_list_pdf

    content = build_models_list_pdf(MODEL_ROWS, exported_by="owner")
    assert len(content) > 0
    assert content[:4] == b"%PDF"


# --- Builders: reports ------------------------------------------------------


def test_build_reports_list_excel() -> None:
    from app.engine.report_center_export import build_reports_list_excel

    content = build_reports_list_excel(REPORT_ROWS, exported_by="owner")
    assert len(content) > 0
    assert "DANH SÁCH BÁO CÁO STUDIO" in _xlsx_title(content)
    values = _xlsx_codes(content)
    assert "RPT_SALES" in values
    assert "RPT_INV" in values


def test_build_reports_list_docx() -> None:
    from app.engine.report_center_export import build_reports_list_docx

    content = build_reports_list_docx(REPORT_ROWS, exported_by="owner")
    assert len(content) > 0
    doc_xml = _docx_text(content)
    assert "RPT_SALES" in doc_xml
    assert "DANH SÁCH BÁO CÁO STUDIO" in doc_xml


def test_build_reports_list_pdf() -> None:
    from app.engine.report_center_export import build_reports_list_pdf

    content = build_reports_list_pdf(REPORT_ROWS, exported_by="owner")
    assert len(content) > 0
    assert content[:4] == b"%PDF"


# --- Service: models (DB thật, fixture gọn theo mẫu test_page_report_models) ---


@pytest.fixture()
def center_export_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from app.core.config import get_settings

    db_path = tmp_path / "center_export.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    get_settings.cache_clear()
    engine = create_engine(db_url, echo=False)
    metadata.create_all(engine)
    for mod in (
        "app.db.engine",
        "app.services.menu_sync",
        "app.services.perm",
        "app.services.data_source",
        "app.services.semantic_model",
        "app.services.semantic_model_validate",
        "app.services.report_center_export",
        "app.services.report_studio",
        "app.services.smtp_settings",
        "app.services.email_template",
        "app.services.mail_template_studio",
    ):
        monkeypatch.setattr(f"{mod}.get_recon_engine", lambda: engine)

    from app.services.menu_sync import sync_from_code
    from app.services.perm import clear_perm_cache
    from app.services.semantic_model import create_model

    sync_from_code(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        for uid, uname in [(1, "admin"), (2, "owner"), (3, "viewer")]:
            conn.execute(
                text(
                    "INSERT INTO RECON_USER (ID, USERNAME, FULL_NAME, PASSWORD_HASH, "
                    "IS_ACTIVE, MUST_CHANGE_PW, FAILED_COUNT, SESSION_VERSION, "
                    "CREATED_BY, CREATED_AT, UPDATED_AT, ROW_VERSION) "
                    "VALUES (:id, :u, :u, 'hash', 'Y', 'N', 0, 1, 'SEED', :now, :now, 1)"
                ),
                {"id": uid, "u": uname, "now": now},
            )
        ds_res = conn.execute(
            recon_data_source.insert().values(
                NAME="ORACLE_FIN_DEV",
                ENV="DEV",
                PURPOSE="SOURCE",
                DB_TYPE="SQLITE",
                FILE_PATH=str(db_path),
                DEFAULT_SCHEMA="main",
                CALL_TIMEOUT_S=60,
                MAX_ROWS=10000,
                IS_ACTIVE="Y",
                IS_CURRENT_METADATA="N",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        assert ds_res.inserted_primary_key is not None
        ds_id = int(ds_res.inserted_primary_key[0])

    seed_perm_basics(engine, {1: ["ADMIN"], 2: ["TEMPLATE_OWNER"], 3: ["VIEWER"]})
    clear_perm_cache()

    m1 = create_model(
        _owner(),
        {"code": "FIN_SALES", "name": "Mô hình doanh thu", "data_source_id": ds_id},
    )
    assert m1.ok, m1.message
    m2 = create_model(
        _owner(),
        {"code": "ACC_INV", "name": "Mô hình hóa đơn", "data_source_id": ds_id},
    )
    assert m2.ok, m2.message
    try:
        yield engine, ds_id
    finally:
        clear_perm_cache()
        engine.dispose()


def test_export_models_list_excel_filters_and_gate(center_export_env) -> None:
    import app.services.report_center_export as svc

    res = svc.export_models_list_excel(_owner())
    assert res.ok, res.message
    assert str(res.data["filename"]).startswith("danh_sach_model_")
    assert str(res.data["filename"]).endswith(".xlsx")
    values = _xlsx_codes(res.data["content"])
    assert "FIN_SALES" in values and "ACC_INV" in values

    res_q = svc.export_models_list_excel(_owner(), search_term="hóa đơn")
    assert res_q.ok
    values_q = _xlsx_codes(res_q.data["content"])
    assert "ACC_INV" in values_q and "FIN_SALES" not in values_q

    res_st = svc.export_models_list_excel(_owner(), status_filter="DRAFT")
    assert res_st.ok
    values_st = _xlsx_codes(res_st.data["content"])
    assert "FIN_SALES" in values_st and "ACC_INV" in values_st

    res_v = svc.export_models_list_excel(_viewer())
    assert not res_v.ok


def test_export_models_list_docx_pdf(center_export_env) -> None:
    import app.services.report_center_export as svc

    res_docx = svc.export_models_list_docx(_owner())
    assert res_docx.ok
    assert "FIN_SALES" in _docx_text(res_docx.data["content"])

    res_pdf = svc.export_models_list_pdf(_owner())
    assert res_pdf.ok
    assert res_pdf.data["content"][:4] == b"%PDF"


def test_send_models_list_email_requires_smtp(center_export_env) -> None:
    import app.services.report_center_export as svc

    res = svc.send_models_list_email(_owner(), ["a@b.com"], ["XLSX"])
    assert not res.ok
    assert "SMTP" in (res.message or "")


# --- Service: reports (list_studio_reports giả lập, chỉ kiểm tra lọc + gate) ---


class _FakeResult:
    def __init__(self, data: list[dict[str, Any]]) -> None:
        self.ok = True
        self.data = data
        self.message = ""


def _canned_reports() -> list[dict[str, Any]]:
    return [
        {
            "id": 11,
            "code": "RPT_SALES",
            "name": "Báo cáo doanh thu",
            "category_code": "",
            "model_code": "M_SALES",
            "model_version_id": 101,
            "version_no": 1,
            "visual_count": 3,
            "version_status": "DRAFT",
            "is_active": True,
        },
        {
            "id": 12,
            "code": "RPT_INV",
            "name": "Báo cáo hóa đơn",
            "category_code": "",
            "model_code": "M_INV",
            "model_version_id": 102,
            "version_no": 2,
            "visual_count": 1,
            "version_status": "ACTIVE",
            "is_active": True,
        },
    ]


def test_export_reports_list_filters_and_gate(center_export_env, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.services.report_center_export as svc

    monkeypatch.setattr(svc, "list_studio_reports", lambda ctx: _FakeResult(_canned_reports()))

    res = svc.export_reports_list_excel(_owner())
    assert res.ok, res.message
    assert str(res.data["filename"]).startswith("danh_sach_bao_cao_")
    values = _xlsx_codes(res.data["content"])
    assert "RPT_SALES" in values and "RPT_INV" in values

    res_q = svc.export_reports_list_excel(_owner(), search_term="hóa đơn")
    assert "RPT_INV" in _xlsx_codes(res_q.data["content"])
    assert "RPT_SALES" not in _xlsx_codes(res_q.data["content"])

    res_model = svc.export_reports_list_excel(_owner(), model_code="M_SALES")
    assert "RPT_SALES" in _xlsx_codes(res_model.data["content"])
    assert "RPT_INV" not in _xlsx_codes(res_model.data["content"])

    res_st = svc.export_reports_list_excel(_owner(), status_filter="ACTIVE")
    assert "RPT_INV" in _xlsx_codes(res_st.data["content"])
    assert "RPT_SALES" not in _xlsx_codes(res_st.data["content"])

    res_v = svc.export_reports_list_excel(_viewer())
    assert not res_v.ok


def test_send_reports_list_email_requires_smtp(center_export_env, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.services.report_center_export as svc

    monkeypatch.setattr(svc, "list_studio_reports", lambda ctx: _FakeResult(_canned_reports()))
    res = svc.send_reports_list_email(_owner(), ["a@b.com"], ["PDF"])
    assert not res.ok
    assert "SMTP" in (res.message or "")
