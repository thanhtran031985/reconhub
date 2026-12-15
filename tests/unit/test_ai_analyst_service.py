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
    from app.schemas.ai_analyst import (
        AiAnalystAskDTO,
        AiAnalystModelFieldCfgDTO,
        AiAnalystRetestDTO,
        AiAnalystSessionCreateDTO,
    )
    from app.services.ai_analyst import (
        ask_question,
        create_session,
        delete_session,
        get_message_table_page,
        get_model_ai_fields_config,
        get_session_detail,
        list_sessions,
        prepare_export_file,
        retest_message,
        save_model_ai_fields_config,
        switch_message_chart_view,
    )

    op1 = analyst_env["op1"]
    op2 = analyst_env["op2"]
    eng = analyst_env["engine"]

    # Phương án B: cấu hình field gửi LLM theo MODEL_ID
    cfg0 = get_model_ai_fields_config(op1, 10, 100)
    assert cfg0.ok and cfg0.data["total_fields"] == 2
    save_cfg = save_model_ai_fields_config(op1, AiAnalystModelFieldCfgDTO(model_id=10, field_codes=["BRANCH_NAME", "AMOUNT"]))
    assert save_cfg.ok
    cfg1 = get_model_ai_fields_config(op1, 10, 100)
    assert cfg1.data["selected_codes"] == ["BRANCH_NAME", "AMOUNT"]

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
    assert len(asst_msg["trace"]["steps"]) >= 4
    assert "FACT_SALES_DEMO" in asst_msg["trace"]["sql_explanation"]
    # Title cột bảng phải dùng display_name tiếng Việt từ Semantic Model, không lấy tên cột DB thô
    col_labels = [c["label"] for c in (ask_res.data["query_result"].get("columns") or [])]
    assert "Chi nhánh" in col_labels
    assert "Tổng doanh thu" in col_labels

    # Kiểm tra phân trang bảng page_size=20 qua get_message_table_page
    pg_res = get_message_table_page(op1, msg_id, page=1, page_size=20)
    assert pg_res.ok and pg_res.data["total"] == 2
    assert [c["label"] for c in pg_res.data["columns"]] == col_labels

    # Tạo 2 phiên trùng tiêu đề mặc định -> tự đánh số tránh trùng tên & tự đổi theo câu hỏi đầu
    s_dup1 = create_session(
        op1,
        AiAnalystSessionCreateDTO(title="Phân tích dữ liệu mới", model_id=10, model_version_id=100, ollama_model="qwen2.5:7b"),
    )
    s_dup2 = create_session(
        op1,
        AiAnalystSessionCreateDTO(title="Phân tích dữ liệu mới", model_id=10, model_version_id=100, ollama_model="qwen2.5:7b"),
    )
    assert s_dup1.ok and s_dup2.ok
    assert s_dup1.data["title"] != s_dup2.data["title"]
    listed = list_sessions(op1)
    assert listed.ok and len(listed.data) >= 3
    ask_rename = ask_question(
        op1,
        AiAnalystAskDTO(session_id=int(s_dup1.data["id"]), question="Doanh số chi nhánh Hà Nội"),
        ollama_client=_FakeOllamaClient(fake_reply),  # type: ignore[arg-type]
    )
    assert ask_rename.ok
    det_renamed = get_session_detail(op1, int(s_dup1.data["id"]))
    assert det_renamed.ok and det_renamed.data["session"]["title"] == "Doanh số chi nhánh Hà Nội"
    delete_session(op1, int(s_dup1.data["id"]))
    delete_session(op1, int(s_dup2.data["id"]))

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

    # Đổi kiểu hiển thị inline mà không cần chạy lại SQL
    sw_res = switch_message_chart_view(op1, msg_id, "table")
    assert sw_res.ok and sw_res.data["chart_spec"]["chart_type"] == "table"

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


def test_resolve_ollama_runtime_config_dynamic_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.ai_analyst import resolve_ollama_runtime_config

    monkeypatch.delenv("OLLAMA_TIMEOUT_SEC", raising=False)
    cfg_default = resolve_ollama_runtime_config()
    assert cfg_default["timeout_sec"] >= 300

    monkeypatch.setenv("OLLAMA_TIMEOUT_SEC", "420")
    cfg_env = resolve_ollama_runtime_config()
    assert cfg_env["timeout_sec"] == 420

    cfg_override = resolve_ollama_runtime_config(timeout_override=900)
    assert cfg_override["timeout_sec"] == 900


def test_stale_orphaned_running_message_auto_recovered(analyst_env: dict[str, Any]) -> None:
    import json

    from app.core.time import utc_now_naive
    from app.repo.ai_analyst_repo import insert_message
    from app.schemas.ai_analyst import AiAnalystSessionCreateDTO
    from app.services.ai_analyst import create_session, delete_session, get_session_detail

    op1 = analyst_env["op1"]
    eng = analyst_env["engine"]
    sres = create_session(
        op1,
        AiAnalystSessionCreateDTO(title="Phiên gián đoạn", model_id=10, model_version_id=100, ollama_model="qwen2.5:7b"),
    )
    assert sres.ok
    sid = int(sres.data["id"])
    with eng.begin() as conn:
        insert_message(
            conn,
            session_id=sid,
            role="ASSISTANT",
            content="Đang xử lý...",
            created_by="op1",
            now=utc_now_naive(),
            trace_json=json.dumps(
                {
                    "started_at_ms": 1700000000000,
                    "steps": [{"step": 2, "title": "Chờ LLM", "status": "RUNNING", "started_at_ms": 1700000000000}],
                }
            ),
            status="RUNNING",
        )
    det = get_session_detail(op1, sid)
    assert det.ok
    msg = det.data["messages"][0]
    assert msg["status"] == "ERROR"
    assert msg["trace"]["steps"][0]["status"] == "ERROR"

    # Kiểm tra get_running_message_progress (đọc nhẹ 1 message + Anti-IDOR)
    op2 = analyst_env["op2"]
    prog_ok = pytest.importorskip("app.services.ai_analyst").get_running_message_progress(op1, int(msg["id"]))
    assert prog_ok.ok and int(prog_ok.data["id"]) == int(msg["id"])
    prog_idor = pytest.importorskip("app.services.ai_analyst").get_running_message_progress(op2, int(msg["id"]))
    assert not prog_idor.ok and prog_idor.code == ErrorCode.FORBIDDEN
    delete_session(op1, sid)


def test_ai_analyst_multi_llm_from_ocr_provider(analyst_env: dict[str, Any]) -> None:
    import httpx

    from app.core.crypto import encrypt_secret
    from app.core.time import utc_now_naive
    from app.db.metadata import recon_ocr_provider
    from app.engine.ocr_llm import GeminiNativeProvider, OpenAICompatibleProvider
    from app.services.ai_analyst import _build_llm_client_for_selection, list_ollama_models_for_analyst

    eng = analyst_env["engine"]
    op1 = analyst_env["op1"]
    now = utc_now_naive()
    with eng.begin() as conn:
        r1 = conn.execute(
            recon_ocr_provider.insert().values(
                CODE="GEM_FLASH",
                NAME="Gemini Flash",
                PROVIDER_TYPE="GEMINI",
                BASE_URL="https://generativelanguage.googleapis.com",
                MODEL_NAME="gemini-2.5-flash",
                EXEC_MODE="TEXT_ONLY",
                API_KEY_ENC=encrypt_secret("secret-gemini-key"),
                TIMEOUT_SEC=120,
                PRIORITY=1,
                ALLOW_PRIVATE_NET="N",
                IS_DEFAULT="Y",
                IS_ACTIVE="Y",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_BY="admin",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )
        gem_id = int(r1.inserted_primary_key[0])
        r2 = conn.execute(
            recon_ocr_provider.insert().values(
                CODE="OAI_4O",
                NAME="GPT-4o Mini",
                PROVIDER_TYPE="OPENAI_COMPATIBLE",
                BASE_URL="https://api.openai.com/v1",
                MODEL_NAME="gpt-4o-mini",
                EXEC_MODE="TEXT_ONLY",
                API_KEY_ENC=encrypt_secret("secret-openai-key"),
                TIMEOUT_SEC=90,
                PRIORITY=2,
                ALLOW_PRIVATE_NET="N",
                IS_DEFAULT="N",
                IS_ACTIVE="Y",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_BY="admin",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )
        oai_id = int(r2.inserted_primary_key[0])

    res = list_ollama_models_for_analyst(op1, ollama_client=_FakeOllamaClient("{}"))  # type: ignore[arg-type]
    assert res.ok
    choices = res.data["choices"]
    assert len(choices) == 2
    assert choices[0]["value"] == f"provider:{gem_id}"
    assert "[Gemini]" in choices[0]["label"]
    assert choices[1]["value"] == f"provider:{oai_id}"
    assert "[OpenAI]" in choices[1]["label"]
    assert "secret-gemini-key" not in str(res.data)
    assert "secret-openai-key" not in str(res.data)

    prov_gem, _, lock_gem = _build_llm_client_for_selection(f"provider:{gem_id}", timeout_override=150)
    assert isinstance(prov_gem, GeminiNativeProvider)
    assert prov_gem.config.timeout_sec == 150
    assert lock_gem is False

    prov_oai, _, lock_oai = _build_llm_client_for_selection(f"provider:{oai_id}", timeout_override=75)
    assert isinstance(prov_oai, OpenAICompatibleProvider)
    assert prov_oai.config.timeout_sec == 75
    assert lock_oai is False

    # Kiểm tra chat_completion hoạt động với MockTransport
    prov_oai._transport = httpx.MockTransport(  # type: ignore[attr-defined]
        lambda _req: httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"intent":{},"chart_spec":{},"summary":"ok"}'}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 8},
            },
        )
    )
    prov_oai._resolver = lambda _host, _port: ["93.184.216.34"]  # type: ignore[attr-defined]
    raw_txt, metrics = prov_oai.chat_completion([{"role": "user", "content": "test"}])
    assert '"summary":"ok"' in raw_txt
    assert metrics == {"prompt_tokens": 12, "eval_tokens": 8}
