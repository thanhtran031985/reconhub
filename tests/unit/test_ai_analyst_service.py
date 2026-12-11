"""Unit tests Bước 3 — Engine Export (.xlsx/.docx), Repo, Service RBAC/Anti-IDOR & Audit."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import openpyxl
import pytest
from docx import Document
from sqlalchemy import create_engine, select

from app.core.context import Ctx, Role
from app.db.metadata import (
    metadata,
    recon_audit_log,
    recon_data_source,
    recon_rpt_model,
    recon_rpt_model_field,
    recon_rpt_model_measure,
    recon_rpt_model_table,
    recon_rpt_model_ver,
    recon_user,
)
from app.engine.ai_analyst_export import export_ai_analyst_docx, export_ai_analyst_xlsx
from app.schemas.errors import ErrorCode


@dataclass
class _FakeChatResp:
    content: str
    model: str = "qwen2.5:7b"
    total_duration_ms: int = 80


class _FakeOllamaClient:
    def __init__(self, reply_json: str) -> None:
        self._reply = reply_json

    def chat(self, **kwargs: Any) -> _FakeChatResp:
        return _FakeChatResp(content=self._reply)

    def list_installed_models(self) -> list[Any]:
        return []


def test_export_xlsx_and_docx_engines(tmp_path: Path) -> None:
    cols = [
        {"key": "BRANCH", "label": "Chi nhánh", "data_type": "STRING"},
        {"key": "TOTAL_AMT", "label": "Doanh thu", "data_type": "NUMBER"},
    ]
    rows = [
        {"BRANCH": "Hà Nội", "TOTAL_AMT": 1500000},
        {"BRANCH": "TP.HCM", "TOTAL_AMT": 2300000},
    ]

    xlsx_path = export_ai_analyst_xlsx(
        tmp_path / "out.xlsx",
        title="Phân tích doanh thu",
        question="Doanh thu theo chi nhánh?",
        summary="TP.HCM cao hơn Hà Nội.",
        model_name="DTP_SALES",
        compiled_sql="SELECT BRANCH, SUM(AMOUNT) AS TOTAL_AMT FROM FACT_SALES GROUP BY BRANCH",
        columns=cols,
        rows=rows,
    )
    assert xlsx_path.exists()
    wb = openpyxl.load_workbook(xlsx_path)
    assert wb.sheetnames == ["Du lieu ket qua", "Ngu canh & SQL"]
    ws_data = wb["Du lieu ket qua"]
    assert ws_data["A1"].value == "Chi nhánh"
    assert ws_data["B2"].value == 1500000
    ws_ctx = wb["Ngu canh & SQL"]
    assert "Doanh thu theo chi nhánh?" in str(ws_ctx["B2"].value)

    docx_path = export_ai_analyst_docx(
        tmp_path / "out.docx",
        title="Phân tích doanh thu",
        question="Doanh thu theo chi nhánh?",
        summary="TP.HCM cao hơn Hà Nội.",
        model_name="DTP_SALES",
        compiled_sql="SELECT BRANCH, SUM(AMOUNT) AS TOTAL_AMT FROM FACT_SALES GROUP BY BRANCH",
        columns=cols,
        rows=rows,
    )
    assert docx_path.exists()
    doc = Document(str(docx_path))
    full_text = "\n".join(p.text for p in doc.paragraphs)
    assert "Phân tích doanh thu" in full_text
    assert "Doanh thu theo chi nhánh?" in full_text
    assert len(doc.tables) == 1
    assert doc.tables[0].cell(1, 0).text == "Hà Nội"


@pytest.fixture()
def analyst_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db_path = tmp_path / "test_analyst.db"
    eng = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    metadata.create_all(eng)

    # Tạo bảng dữ liệu nguồn mẫu ngay trong SQLite
    with eng.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE FACT_SALES_DEMO (ID INTEGER PRIMARY KEY, BRANCH_NAME TEXT, AMOUNT INTEGER)"
        )
        conn.exec_driver_sql(
            "INSERT INTO FACT_SALES_DEMO (ID, BRANCH_NAME, AMOUNT) VALUES (1, 'Hà Nội', 100), (2, 'Đà Nẵng', 250)"
        )
        now = pytest.importorskip("app.core.time").utc_now_naive()
        conn.execute(
            recon_user.insert().values(
                ID=1,
                USERNAME="admin",
                FULL_NAME="Admin",
                PASSWORD_HASH="x",
                IS_ACTIVE="Y",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        conn.execute(
            recon_user.insert().values(
                ID=2,
                USERNAME="op1",
                FULL_NAME="Operator 1",
                PASSWORD_HASH="x",
                IS_ACTIVE="Y",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        conn.execute(
            recon_user.insert().values(
                ID=3,
                USERNAME="op2",
                FULL_NAME="Operator 2",
                PASSWORD_HASH="x",
                IS_ACTIVE="Y",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        conn.execute(
            recon_data_source.insert().values(
                ID=1,
                NAME="SQLite Local",
                ENV="DEV",
                DB_TYPE="SQLITE",
                FILE_PATH=str(db_path),
                PURPOSE="SOURCE",
                IS_ACTIVE="Y",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        conn.execute(
            recon_rpt_model.insert().values(
                ID=10,
                CODE="DEMO_SALES",
                NAME="Doanh thu Demo",
                DATA_SOURCE_ID=1,
                ACTIVE_VERSION_ID=100,
                IS_ARCHIVED="N",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_BY="admin",
                UPDATED_AT=now,
            )
        )
        conn.execute(
            recon_rpt_model_ver.insert().values(
                ID=100,
                MODEL_ID=10,
                VERSION_NO=1,
                STATUS="ACTIVE",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_BY="admin",
                UPDATED_AT=now,
            )
        )
        conn.execute(
            recon_rpt_model_table.insert().values(
                ID=1,
                MODEL_VERSION_ID=100,
                SOURCE_OWNER="",
                SOURCE_OBJECT="FACT_SALES_DEMO",
                DISPLAY_NAME="Doanh thu Demo",
                ALIAS="fact",
                TABLE_ROLE="FACT",
                GRAIN_DESC="1 dòng = 1 giao dịch",
            )
        )
        conn.execute(
            recon_rpt_model_field.insert().values(
                ID=11,
                TABLE_ID=1,
                FIELD_CODE="BRANCH_NAME",
                SOURCE_COLUMN="BRANCH_NAME",
                DISPLAY_NAME="Chi nhánh",
                DATA_TYPE="STRING",
                FIELD_ROLE="DIMENSION",
                IS_VISIBLE="Y",
                DISPLAY_ORDER=1,
            )
        )
        conn.execute(
            recon_rpt_model_field.insert().values(
                ID=12,
                TABLE_ID=1,
                FIELD_CODE="AMOUNT",
                SOURCE_COLUMN="AMOUNT",
                DISPLAY_NAME="Doanh thu",
                DATA_TYPE="NUMBER",
                FIELD_ROLE="MEASURE_CANDIDATE",
                DEFAULT_AGG="SUM",
                IS_VISIBLE="Y",
                DISPLAY_ORDER=2,
            )
        )
        conn.execute(
            recon_rpt_model_measure.insert().values(
                ID=21,
                MODEL_VERSION_ID=100,
                CODE="TOTAL_AMOUNT",
                NAME="Tổng doanh thu",
                MEASURE_TYPE="SIMPLE",
                TABLE_ID=1,
                BASE_FIELD_ID=12,
                AGGREGATION="SUM",
            )
        )

    import app.db.engine as db_engine
    import app.services.ai_analyst as ai_svc
    import app.services.perm as perm_svc
    import app.services.semantic_model as sm_svc
    import app.services.semantic_query as sq_svc
    from app.core.config import get_settings

    sq_svc.invalidate_semantic_query_cache()
    monkeypatch.setattr(db_engine, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(ai_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(sm_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(sq_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(perm_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(perm_svc, "effective_menus", lambda ctx, engine=None: {"ai_analyst", "report_center"})

    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    settings = get_settings()
    monkeypatch.setattr(settings, "RECON_STORAGE_DIR", str(storage_dir))

    return {
        "engine": eng,
        "admin": Ctx(user_id=1, username="admin", full_name="Admin", role=Role.ADMIN),
        "op1": Ctx(user_id=2, username="op1", full_name="Operator 1", role=Role.OPERATOR),
        "op2": Ctx(user_id=3, username="op2", full_name="Operator 2", role=Role.OPERATOR),
        "viewer_no_menu": Ctx(user_id=4, username="v1", full_name="Viewer", role=Role.VIEWER),
    }


def test_ai_analyst_service_flow_anti_idor_and_audit(analyst_env: dict[str, Any]) -> None:
    from app.schemas.ai_analyst import AiAnalystAskDTO, AiAnalystRetestDTO, AiAnalystSessionCreateDTO
    from app.services.ai_analyst import (
        ask_question,
        create_session,
        delete_session,
        get_session_detail,
        prepare_export_file,
        retest_message,
    )

    op1 = analyst_env["op1"]
    op2 = analyst_env["op2"]
    eng = analyst_env["engine"]

    sess_res = create_session(
        op1,
        AiAnalystSessionCreateDTO(
            title="Phân tích Demo",
            model_id=10,
            model_version_id=100,
            ollama_model="qwen2.5:7b",
        ),
    )
    assert sess_res.ok, sess_res.message
    sess_id = int(sess_res.data["id"])

    fake_reply = (
        '{"intent":{"dimensions":[{"field_id":11}],"measures":[{"measure_id":21}],'
        '"visual_type":"BAR","limit":50},'
        '"chart_spec":{"chart_type":"bar","title":"Doanh thu theo chi nhánh","x_field":"BRANCH_NAME","y_fields":["TOTAL_AMOUNT"]},'
        '"summary":"Tổng doanh thu theo chi nhánh."}'
    )
    ask_res = ask_question(
        op1,
        AiAnalystAskDTO(session_id=sess_id, question="Doanh thu theo chi nhánh?"),
        ollama_client=_FakeOllamaClient(fake_reply),  # type: ignore[arg-type]
    )
    assert ask_res.ok, ask_res.message
    asst_msg = ask_res.data["assistant_message"]
    msg_id = int(asst_msg["id"])
    assert asst_msg["row_count"] == 2
    assert "SELECT" in asst_msg["compiled_sql"].upper()

    # Anti-IDOR: op2 không được xem phiên của op1
    idor_detail = get_session_detail(op2, sess_id)
    assert not idor_detail.ok
    assert idor_detail.code == ErrorCode.FORBIDDEN

    # Anti-IDOR: op2 không được tải export từ msg của op1
    idor_export = prepare_export_file(op2, msg_id, "xlsx")
    assert not idor_export.ok
    assert idor_export.code == ErrorCode.FORBIDDEN

    # op1 export xlsx & docx thành công + ghi audit log
    xlsx_res = prepare_export_file(op1, msg_id, "xlsx")
    assert xlsx_res.ok, xlsx_res.message
    assert Path(xlsx_res.data["file_path"]).exists()

    docx_res = prepare_export_file(op1, msg_id, "docx")
    assert docx_res.ok, docx_res.message
    assert Path(docx_res.data["file_path"]).exists()

    # Chạy lại Test SQL (retest)
    retest_res = retest_message(op1, AiAnalystRetestDTO(msg_id=msg_id, chart_type="line", limit=10))
    assert retest_res.ok, retest_res.message
    assert retest_res.data["row_count"] == 2
    assert retest_res.data["chart_spec"]["chart_type"] == "line"

    # Kiểm tra audit log đã ghi export
    with eng.connect() as conn:
        audits = conn.execute(
            select(recon_audit_log).where(recon_audit_log.c.ENTITY == "AI_ANALYST_MSG")
        ).all()
        assert len(audits) >= 2

    # op2 không được xóa phiên của op1
    idor_del = delete_session(op2, sess_id)
    assert not idor_del.ok
    assert idor_del.code == ErrorCode.FORBIDDEN

    # op1 xóa phiên thành công
    del_res = delete_session(op1, sess_id)
    assert del_res.ok
