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
        conn.exec_driver_sql("CREATE TABLE FACT_SALES_DEMO (ID INTEGER PRIMARY KEY, BRANCH_NAME TEXT, AMOUNT INTEGER)")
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
    save_cfg = save_model_ai_fields_config(
        op1, AiAnalystModelFieldCfgDTO(model_id=10, field_codes=["BRANCH_NAME", "AMOUNT"])
    )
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
        AiAnalystSessionCreateDTO(
            title="Phân tích dữ liệu mới", model_id=10, model_version_id=100, ollama_model="qwen2.5:7b"
        ),
    )
    s_dup2 = create_session(
        op1,
        AiAnalystSessionCreateDTO(
            title="Phân tích dữ liệu mới", model_id=10, model_version_id=100, ollama_model="qwen2.5:7b"
        ),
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
        audits = conn.execute(select(recon_audit_log).where(recon_audit_log.c.ENTITY == "AI_ANALYST_MSG")).all()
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
        AiAnalystSessionCreateDTO(
            title="Phiên gián đoạn", model_id=10, model_version_id=100, ollama_model="qwen2.5:7b"
        ),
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


_FAKE_REPLY_OK = (
    '{"intent":{"dimensions":[{"field_id":11}],"measures":[{"measure_id":21}],'
    '"visual_type":"BAR","limit":50},'
    '"chart_spec":{"chart_type":"bar","title":"Doanh thu theo chi nhánh","x_field":"BRANCH_NAME","y_fields":["TOTAL_AMOUNT"]},'
    '"summary":"Tổng doanh thu theo chi nhánh."}'
)


def _create_demo_session(op1: Any, title: str) -> int:
    from app.schemas.ai_analyst import AiAnalystSessionCreateDTO
    from app.services.ai_analyst import create_session

    res = create_session(
        op1,
        AiAnalystSessionCreateDTO(title=title, model_id=10, model_version_id=100, ollama_model="qwen2.5:7b"),
    )
    assert res.ok, res.message
    return int(res.data["id"])


def test_tc_fn_04_tc_sec_03_live_cache_isolated_by_msg_and_username(analyst_env: dict[str, Any]) -> None:
    """TC-FN-04/TC-SEC-03: cache khóa (msg_id, username) — user B không đọc được cache user A."""
    from app.schemas.ai_analyst import AiAnalystAskDTO
    from app.services.ai_analyst import (
        _LIVE_QUERY_RESULTS,
        _cache_live_query_result,
        ask_question,
        delete_session,
        get_cached_query_result,
        get_message_table_page,
    )

    # Cô lập trực tiếp ở tầng cache.
    _cache_live_query_result(999001, "op1", {"rows": [{"BRANCH_NAME": "Hà Nội"}], "total": 1})
    try:
        assert get_cached_query_result(999001, "op1") is not None
        assert get_cached_query_result(999001, "op2") is None
        assert get_cached_query_result(999001, "") is None
        assert get_cached_query_result(999001) is None
    finally:
        _LIVE_QUERY_RESULTS.pop((999001, "op1"), None)

    # Qua luồng ask thật: cache ghi dưới username của người hỏi.
    op1, op2 = analyst_env["op1"], analyst_env["op2"]
    sess_id = _create_demo_session(op1, "Phiên kiểm tra cache")
    ask_res = ask_question(
        op1,
        AiAnalystAskDTO(session_id=sess_id, question="Doanh thu theo chi nhánh?"),
        ollama_client=_FakeOllamaClient(_FAKE_REPLY_OK),  # type: ignore[arg-type]
    )
    assert ask_res.ok, ask_res.message
    msg_id = int(ask_res.data["assistant_message"]["id"])
    cached_a = get_cached_query_result(msg_id, "op1")
    assert cached_a is not None and int(cached_a.get("total") or 0) == 2
    assert get_cached_query_result(msg_id, "op2") is None

    # User B cũng không lấy được trang bảng của message thuộc user A.
    page_b = get_message_table_page(op2, msg_id, page=1, page_size=20)
    assert not page_b.ok and page_b.code == ErrorCode.FORBIDDEN
    delete_session(op1, sess_id)


def test_tc_fn_04_fallback_provider_on_429_and_timeout(analyst_env: dict[str, Any]) -> None:
    """TC-FN-04: provider chính lỗi 429/timeout -> tự chuyển FALLBACK_PROVIDER_ID; lỗi khác không fallback."""
    from app.core.crypto import encrypt_secret
    from app.core.time import utc_now_naive
    from app.db.metadata import recon_ocr_provider
    from app.engine.ollama_client import OllamaClientError
    from app.schemas.errors import ServiceError
    from app.services.ai_analyst import _build_llm_client_with_fallback, _run_planner_with_optional_fallback

    eng = analyst_env["engine"]
    now = utc_now_naive()
    with eng.begin() as conn:
        r_fb = conn.execute(
            recon_ocr_provider.insert().values(
                CODE="FB_PROVIDER",
                NAME="Provider Dự Phòng",
                PROVIDER_TYPE="OPENAI_COMPATIBLE",
                BASE_URL="https://api.openai.com/v1",
                MODEL_NAME="gpt-4o-mini",
                EXEC_MODE="TEXT_ONLY",
                API_KEY_ENC=encrypt_secret("secret-fallback-key"),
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
        fb_id = int(r_fb.inserted_primary_key[0])
        r_main = conn.execute(
            recon_ocr_provider.insert().values(
                CODE="MAIN_PROVIDER",
                NAME="Provider Chính",
                PROVIDER_TYPE="OPENAI_COMPATIBLE",
                BASE_URL="https://api.openai.com/v1",
                MODEL_NAME="gpt-4o",
                EXEC_MODE="TEXT_ONLY",
                API_KEY_ENC=encrypt_secret("secret-main-key"),
                TIMEOUT_SEC=90,
                PRIORITY=1,
                ALLOW_PRIVATE_NET="N",
                IS_DEFAULT="Y",
                IS_ACTIVE="Y",
                FALLBACK_PROVIDER_ID=fb_id,
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_BY="admin",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )
        main_id = int(r_main.inserted_primary_key[0])

    _primary, display_name, _lock, fallback_tuple = _build_llm_client_with_fallback(f"provider:{main_id}")
    assert "Provider Chính" in display_name
    assert fallback_tuple is not None
    assert "Provider Dự Phòng" in fallback_tuple[1]

    bundle: dict[str, Any] = {
        "model": {"id": 10, "code": "DEMO_SALES", "name": "Doanh thu Demo"},
        "version": {"id": 100, "version_no": 1, "status": "ACTIVE"},
        "tables": [
            {
                "id": 1,
                "alias": "fact",
                "source_object": "FACT_SALES_DEMO",
                "table_role": "FACT",
                "is_visible": True,
                "fields": [
                    {
                        "id": 11,
                        "table_id": 1,
                        "field_code": "BRANCH_NAME",
                        "source_column": "BRANCH_NAME",
                        "display_name": "Chi nhánh",
                        "data_type": "STRING",
                        "field_role": "DIMENSION",
                        "is_visible": True,
                        "default_agg": None,
                    },
                    {
                        "id": 12,
                        "table_id": 1,
                        "field_code": "AMOUNT",
                        "source_column": "AMOUNT",
                        "display_name": "Doanh thu",
                        "data_type": "NUMBER",
                        "field_role": "MEASURE_SOURCE",
                        "is_visible": True,
                        "default_agg": "SUM",
                    },
                ],
            }
        ],
        "relationships": [],
        "measures": [
            {
                "id": 21,
                "code": "TOTAL_AMOUNT",
                "name": "Tổng doanh thu",
                "measure_type": "SIMPLE",
                "table_id": 1,
                "base_field_id": 12,
                "aggregation": "SUM",
                "is_visible": True,
            }
        ],
        "rls_policies": [],
    }

    class _FailingClient:
        def __init__(self, exc: Exception) -> None:
            self._exc = exc
            self.calls = 0

        def chat(self, **_kwargs: Any) -> Any:
            self.calls += 1
            raise self._exc

    def _run_with_primary(primary: Any, fallback_client: Any) -> Any:
        return _run_planner_with_optional_fallback(
            primary,
            (fallback_client, "Provider Dự Phòng · gpt-4o-mini", False),
            model_name="Provider Chính · gpt-4o",
            question="Doanh thu theo chi nhánh?",
            bundle=bundle,
            history_ctx=[],
            previous_intent=None,
            allowed_field_codes=None,
            sample_values_map=None,
            verified_queries=None,
            needs_cpu_lock=False,
            on_progress=None,
        )

    # 429 (mã OCR_PROVIDER_CALL_FAILED) và timeout (OCR_OLLAMA_UNREACHABLE) đều fallback.
    for exc in (
        OllamaClientError("Provider trả về HTTP 429 Too Many Requests", details={"status_code": 429}),
        OllamaClientError("Hết thời gian chờ khi gọi nhà cung cấp.", code=ErrorCode.OCR_OLLAMA_UNREACHABLE.value),
    ):
        plan, used_model = _run_with_primary(_FailingClient(exc), _FakeOllamaClient(_FAKE_REPLY_OK))
        assert used_model == "Provider Dự Phòng · gpt-4o-mini"
        assert plan.intent["dimensions"][0]["field_id"] == 11
        assert plan.trace_steps[0]["key"] == "fallback_provider"

    # Lỗi kiểm chứng intent (không phải lỗi provider) thì không gọi fallback.
    fallback_must_not_run = _FailingClient(AssertionError("fallback không được gọi cho lỗi validation"))
    with pytest.raises(ServiceError):
        _run_with_primary(_FakeOllamaClient("không phải JSON"), fallback_must_not_run)
    assert fallback_must_not_run.calls == 0


def test_tc_fn_07_zero_row_value_suggestion(analyst_env: dict[str, Any]) -> None:
    """TC-FN-07: gợi ý giá trị gần khớp khi 0 dòng — trực tiếp và qua luồng ask."""
    from app.schemas.ai_analyst import AiAnalystAskDTO
    from app.schemas.semantic_query import SemanticQueryIntent
    from app.services.ai_analyst import _build_zero_row_suggestion, ask_question, delete_session

    bundle = {
        "tables": [
            {
                "id": 1,
                "fields": [
                    {"id": 11, "field_code": "BRANCH_NAME", "display_name": "Chi nhánh"},
                ],
            }
        ]
    }
    samples = {11: ["Hà Nội", "Đà Nẵng"]}

    def _intent(value: str) -> SemanticQueryIntent:
        return SemanticQueryIntent(
            model_version_id=100,
            dimensions=[{"field_id": 11}],
            measures=[{"measure_id": 21}],
            filters=[{"field_id": 11, "operator": "=", "value": value}],
        )

    hint = _build_zero_row_suggestion(_intent("Ha Noi"), samples, bundle)
    assert hint is not None
    assert "Chi nhánh" in hint and "Hà Nội" in hint
    # Giá trị đã đúng chính xác hoặc không gần giá trị nào thì không gợi ý.
    assert _build_zero_row_suggestion(_intent("Hà Nội"), samples, bundle) is None
    assert _build_zero_row_suggestion(_intent("Cần Thơ"), samples, bundle) is None
    assert _build_zero_row_suggestion(_intent("Ha Noi"), {}, bundle) is None

    # Qua luồng ask: filter 'Ha Noi' (thiếu dấu) trả 0 dòng + gợi ý 'Hà Nội' trong nội dung/warnings.
    op1 = analyst_env["op1"]
    sess_id = _create_demo_session(op1, "Phiên gợi ý 0 dòng")
    reply_zero = (
        '{"intent":{"dimensions":[{"field_id":11}],"measures":[{"measure_id":21}],'
        '"filters":[{"field_id":11,"operator":"=","value":"Ha Noi"}],'
        '"visual_type":"BAR","limit":50},'
        '"chart_spec":{"chart_type":"bar","title":"Doanh thu Hà Nội","x_field":"BRANCH_NAME","y_fields":["TOTAL_AMOUNT"]},'
        '"summary":"Doanh thu chi nhánh Ha Noi."}'
    )
    ask_res = ask_question(
        op1,
        AiAnalystAskDTO(session_id=sess_id, question="Doanh thu chi nhánh Ha Noi?"),
        ollama_client=_FakeOllamaClient(reply_zero),  # type: ignore[arg-type]
    )
    assert ask_res.ok, ask_res.message
    asst = ask_res.data["assistant_message"]
    assert asst["row_count"] == 0
    assert "Gợi ý:" in asst["content"]
    assert "Hà Nội" in asst["content"]
    assert any("Hà Nội" in w for w in (asst["trace"].get("warnings") or []))
    delete_session(op1, sess_id)


def test_tc_fn_10_verified_query_upsert_list_delete_via_service(analyst_env: dict[str, Any]) -> None:
    """TC-FN-10: verified query upsert/list/delete qua service; user khác không lưu mẫu từ phiên không phải của mình."""
    from app.schemas.ai_analyst import AiAnalystAskDTO
    from app.services.ai_analyst import (
        ask_question,
        delete_session,
        list_model_verified_queries,
        remove_verified_query,
        verify_analyst_message_query,
    )

    op1, op2 = analyst_env["op1"], analyst_env["op2"]
    sess_id = _create_demo_session(op1, "Phiên verified query")
    ask_res = ask_question(
        op1,
        AiAnalystAskDTO(session_id=sess_id, question="Doanh thu theo chi nhánh?"),
        ollama_client=_FakeOllamaClient(_FAKE_REPLY_OK),  # type: ignore[arg-type]
    )
    assert ask_res.ok, ask_res.message
    msg_id = int(ask_res.data["assistant_message"]["id"])

    # Anti-IDOR: op2 không lưu mẫu từ message của op1.
    idor = verify_analyst_message_query(op2, msg_id)
    assert not idor.ok and idor.code == ErrorCode.FORBIDDEN

    saved = verify_analyst_message_query(op1, msg_id)
    assert saved.ok, saved.message
    vq_id = int(saved.data["verified_query_id"])
    assert saved.data["question_pattern"] == "Doanh thu theo chi nhánh?"

    listed = list_model_verified_queries(op1, 10)
    assert listed.ok
    assert [int(v["id"]) for v in listed.data] == [vq_id]
    assert listed.data[0]["question_pattern"] == "Doanh thu theo chi nhánh?"
    assert '"field_id": 11' in listed.data[0]["intent_json"]
    assert listed.data[0]["use_count"] == 1

    # Lưu lại cùng câu hỏi -> upsert cùng bản ghi, use_count tăng, không nhân bản.
    saved_again = verify_analyst_message_query(op1, msg_id)
    assert saved_again.ok and int(saved_again.data["verified_query_id"]) == vq_id
    listed2 = list_model_verified_queries(op1, 10)
    assert len(listed2.data) == 1
    assert listed2.data[0]["use_count"] == 2

    removed = remove_verified_query(op1, vq_id)
    assert removed.ok and int(removed.data["deleted_id"]) == vq_id
    assert list_model_verified_queries(op1, 10).data == []
    delete_session(op1, sess_id)


def test_matrix_preview_pivot_numbers_and_one_dimension_fallback() -> None:
    """Follow-up 1012: pivot đúng ô số; 1 dimension fallback Bảng kèm warning, không crash."""
    from app.schemas.semantic_query import SemanticQueryIntent
    from app.services.ai_analyst import build_ai_analyst_matrix_preview

    columns = [
        {"name": "BRANCH", "label": "Chi nhánh", "data_type": "STRING"},
        {"name": "MONTH", "label": "Tháng", "data_type": "STRING"},
        {"name": "TOTAL", "label": "Doanh thu", "data_type": "NUMBER"},
    ]
    rows = [
        {"BRANCH": "Hà Nội", "MONTH": "2026-01", "TOTAL": 100},
        {"BRANCH": "Hà Nội", "MONTH": "2026-02", "TOTAL": 150},
        {"BRANCH": "Đà Nẵng", "MONTH": "2026-01", "TOTAL": 80},
    ]
    intent = SemanticQueryIntent.model_validate(
        {
            "model_version_id": 100,
            "dimensions": [{"field_id": 11}, {"field_id": 12, "date_part": "MONTH"}],
            "measures": [{"measure_id": 21}],
            "visual_type": "MATRIX",
        }
    )
    pivot, warning = build_ai_analyst_matrix_preview(columns, rows, intent)
    assert warning is None
    assert pivot is not None
    assert pivot["row_headers"] == ["Hà Nội", "Đà Nẵng"]
    assert pivot["col_headers"] == ["2026-01", "2026-02"]
    assert pivot["cells"] == [[100, 150], [80, None]]
    assert pivot["row_label"] == "Chi nhánh"

    one_dim = SemanticQueryIntent.model_validate(
        {
            "model_version_id": 100,
            "dimensions": [{"field_id": 11}],
            "measures": [{"measure_id": 21}],
            "visual_type": "MATRIX",
        }
    )
    pivot2, warning2 = build_ai_analyst_matrix_preview(columns[:1] + columns[2:], rows, one_dim)
    assert pivot2 is None
    assert warning2 is not None and "ít nhất 2 chiều" in warning2


def test_matrix_export_table_is_pivoted_not_flat() -> None:
    """Follow-up 1012: dữ liệu xuất Excel khi xem Matrix là bảng chéo, không phải dạng phẳng."""
    from app.schemas.semantic_query import SemanticQueryIntent
    from app.services.ai_analyst import _matrix_export_table

    columns = [
        {"name": "BRANCH", "label": "Chi nhánh", "data_type": "STRING"},
        {"name": "MONTH", "label": "Tháng", "data_type": "STRING"},
        {"name": "TOTAL", "label": "Doanh thu", "data_type": "NUMBER"},
    ]
    rows = [
        {"BRANCH": "Hà Nội", "MONTH": "2026-01", "TOTAL": 100},
        {"BRANCH": "Hà Nội", "MONTH": "2026-02", "TOTAL": 150},
    ]
    intent = SemanticQueryIntent.model_validate(
        {
            "model_version_id": 100,
            "dimensions": [{"field_id": 11}, {"field_id": 12, "date_part": "MONTH"}],
            "measures": [{"measure_id": 21}],
            "visual_type": "MATRIX",
        }
    )
    qdata, warning = _matrix_export_table(columns, rows, intent)
    assert warning is None
    assert qdata is not None
    assert [c["label"] for c in qdata["columns"]] == ["Chi nhánh", "2026-01", "2026-02"]
    assert qdata["rows"] == [{"__row_key": "Hà Nội", "__col_0": 100, "__col_1": 150}]


def test_matrix_chooses_unit_rows_and_date_columns_like_report_studio() -> None:
    """Mẫu reports/16: đơn vị làm hàng, ngày làm cột, một measure doanh thu."""
    from app.schemas.semantic_query import SemanticQueryIntent
    from app.services.ai_analyst import build_ai_analyst_matrix_preview

    columns = [
        {"name": "ORG_CODE", "label": "Đơn vị", "data_type": "STRING"},
        {"name": "INVOICE_DATE", "label": "Ngày hóa đơn", "data_type": "DATE"},
        {"name": "TOTAL", "label": "Doanh thu", "data_type": "NUMBER"},
    ]
    rows = [
        {"ORG_CODE": "BDP", "INVOICE_DATE": "2026-12-01", "TOTAL": 2743106006},
        {"ORG_CODE": "BDP", "INVOICE_DATE": "2026-12-02", "TOTAL": 6395137294},
        {"ORG_CODE": "GML", "INVOICE_DATE": "2026-12-01", "TOTAL": 1103533042},
    ]
    intent = SemanticQueryIntent.model_validate(
        {
            "model_version_id": 100,
            "dimensions": [{"field_id": 11}, {"field_id": 12}],
            "measures": [{"measure_id": 21}],
            "visual_type": "MATRIX",
        }
    )
    pivot, warning = build_ai_analyst_matrix_preview(columns, rows, intent)
    assert warning is None
    assert pivot is not None
    assert pivot["row_headers"] == ["BDP", "GML"]
    assert pivot["col_headers"] == ["2026-12-01", "2026-12-02"]
    assert pivot["row_label"] == "Đơn vị"
    assert pivot["col_label"] == "Ngày hóa đơn"
    assert "Hàng: Đơn vị" in pivot["orientation"]
    assert "Cột: Ngày hóa đơn" in pivot["orientation"]


def test_matrix_does_not_use_mst_as_columns_when_date_dimension_exists() -> None:
    """Ca user gửi: MST/số hóa đơn/tên người thanh toán ở hàng, ngày làm cột."""
    from app.schemas.semantic_query import SemanticQueryIntent
    from app.services.ai_analyst import build_ai_analyst_matrix_preview

    columns = [
        {"name": "ORG_CODE", "label": "Mã đơn vị", "data_type": "STRING"},
        {"name": "INVOICE_NO", "label": "Số hóa đơn", "data_type": "STRING"},
        {"name": "PAYER_NAME", "label": "Tên người thanh toán", "data_type": "STRING"},
        {"name": "MST", "label": "MST", "data_type": "STRING"},
        {"name": "INVOICE_DATE", "label": "Ngày hóa đơn", "data_type": "DATE"},
        {"name": "TOTAL", "label": "Tổng tiền", "data_type": "NUMBER"},
        {"name": "CONT_COUNT", "label": "Số container", "data_type": "NUMBER"},
        {"name": "TEU", "label": "Teu (SUM)", "data_type": "NUMBER"},
    ]
    rows = [
        {
            "ORG_CODE": "GML",
            "INVOICE_NO": f"C26TGN{idx:07d}",
            "PAYER_NAME": f"Công ty {idx}",
            "MST": f"370245{idx:04d}",
            "INVOICE_DATE": "2026-12-01",
            "TOTAL": 1000 + idx,
            "CONT_COUNT": idx,
            "TEU": idx * 2,
        }
        for idx in range(60)
    ]
    intent = SemanticQueryIntent.model_validate(
        {
            "model_version_id": 100,
            "dimensions": [{"field_id": idx} for idx in range(11, 16)],
            "measures": [{"measure_id": idx} for idx in range(21, 24)],
            "visual_type": "MATRIX",
        }
    )
    pivot, warning = build_ai_analyst_matrix_preview(columns, rows, intent)
    assert warning is None
    assert pivot is not None
    assert pivot["col_label"] == "Ngày hóa đơn"
    assert pivot["col_headers"] == [
        "2026-12-01 · Tổng tiền",
        "2026-12-01 · Số container",
        "2026-12-01 · Teu (SUM)",
    ]
    assert "MST" in pivot["row_label"]
    assert len(pivot["row_headers"]) == 60
    assert pivot["truncated"] is False


def test_matrix_display_limit_200_by_36_reports_exact_truncation() -> None:
    """Giới hạn hiển thị mới 200x36; vượt thì warning ghi số hàng/cột đã cắt thật."""
    from app.schemas.semantic_query import SemanticQueryIntent
    from app.services.ai_analyst import build_ai_analyst_matrix_preview

    columns = [
        {"name": "BRANCH", "label": "Chi nhánh", "data_type": "STRING"},
        {"name": "MONTH", "label": "Tháng", "data_type": "STRING"},
        {"name": "TOTAL", "label": "Doanh thu", "data_type": "NUMBER"},
    ]
    rows = [
        {"BRANCH": f"CN{branch:03d}", "MONTH": f"M{month:02d}", "TOTAL": branch * 100 + month}
        for branch in range(250)
        for month in range(40)
        if branch == month or month == 0
    ]
    intent = SemanticQueryIntent.model_validate(
        {
            "model_version_id": 100,
            "dimensions": [{"field_id": 11}, {"field_id": 12, "date_part": "MONTH"}],
            "measures": [{"measure_id": 21}],
            "visual_type": "MATRIX",
        }
    )
    pivot, warning = build_ai_analyst_matrix_preview(columns, rows, intent)
    assert pivot is not None
    assert len(pivot["row_headers"]) == 200
    assert len(pivot["col_headers"]) == 36
    assert pivot["total_row_headers"] == 250
    assert pivot["total_col_headers"] == 40
    assert pivot["truncated"] is True
    assert warning is not None
    assert "200 hàng × 36 cột" in warning
    assert "200/250 hàng" in warning
    assert "36/40 cột" in warning
    assert "đã cắt 50 hàng, 4 cột" in warning


def test_matrix_all_identifier_dimensions_warns_instead_of_exploding_silently() -> None:
    """Mọi chiều đều là định danh nhiều giá trị: chọn ít xấu nhất kèm warning rõ."""
    from app.schemas.semantic_query import SemanticQueryIntent
    from app.services.ai_analyst import build_ai_analyst_matrix_preview

    columns = [
        {"name": "INVOICE_NO", "label": "Số hóa đơn", "data_type": "STRING"},
        {"name": "MST", "label": "MST", "data_type": "STRING"},
        {"name": "TOTAL", "label": "Doanh thu", "data_type": "NUMBER"},
    ]
    rows = [
        {"INVOICE_NO": f"HD{idx:04d}", "MST": f"3702{idx:06d}", "TOTAL": idx}
        for idx in range(80)
    ]
    intent = SemanticQueryIntent.model_validate(
        {
            "model_version_id": 100,
            "dimensions": [{"field_id": 11}, {"field_id": 12}],
            "measures": [{"measure_id": 21}],
            "visual_type": "MATRIX",
        }
    )
    pivot, warning = build_ai_analyst_matrix_preview(columns, rows, intent)
    assert pivot is not None
    assert len(pivot["col_headers"]) == 36
    assert warning is not None
    assert "80 giá trị phân biệt" in warning
    assert "dạng Bảng" in warning


def test_compile_sql_preview_uses_intent_limit_not_export_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    """SQL preview mặc định LIMIT 10000, không bị export cap biến thành 100000."""
    from types import SimpleNamespace

    import app.services.ai_analyst as svc
    from app.schemas.semantic_query import SemanticQueryIntent

    captured: dict[str, Any] = {}

    def fake_compile(resolved: Any, intent: Any, **kwargs: Any) -> Any:
        captured.update(kwargs)
        captured["intent_limit"] = intent.limit
        return SimpleNamespace(sql=f"SELECT 1 LIMIT {intent.limit}", binds={})

    monkeypatch.setattr(svc, "resolve_semantic_plan", lambda intent, bundle: object())
    monkeypatch.setattr(svc, "compile_semantic_query", fake_compile)
    monkeypatch.setattr(svc, "explain_compiled_sql", lambda *args: "ok")
    intent = SemanticQueryIntent.model_validate(
        {
            "model_version_id": 100,
            "dimensions": [{"field_id": 11}],
            "measures": [{"measure_id": 21}],
            "limit": 10000,
        }
    )
    sql, _binds, _explanation = svc._compile_sql_preview(
        {"data_source": {"db_type": "SQLITE"}}, intent, username="op1"
    )
    assert sql.endswith("LIMIT 10000")
    assert captured["intent_limit"] == 10000
    assert "export_max_rows" not in captured
