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
    assert metrics == {"prompt_tokens": 12, "eval_tokens": 8, "thinking_level": "auto"}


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
    assert [c["label"] for c in qdata["columns"]] == ["Chi nhánh", "2026-01", "2026-02", "Tổng cộng"]
    assert qdata["columns"][-1]["is_total"] is True
    assert qdata["rows"] == [
        {"__row_key": "Hà Nội", "__col_0": 100, "__col_1": 150, "__sum_0": 250},
        {"__row_key": "Tổng cộng", "__is_total_row": True, "__col_0": 100, "__col_1": 150, "__sum_0": 250},
    ]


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


def test_thinking_level_mapping_and_ollama_fallback() -> None:
    import json

    import httpx

    from app.engine.ocr_llm import (
        AnthropicProvider,
        GeminiNativeProvider,
        LlmProviderConfig,
        OllamaLocalProvider,
        OpenAICompatibleProvider,
    )
    from app.schemas.ai_analyst import AiAnalystAskDTO

    dto = AiAnalystAskDTO(session_id=1, question="test", thinking_level="HIGH")
    assert dto.thinking_level == "high"

    captured: list[dict[str, object]] = []

    def _transport(body: dict[str, object]) -> httpx.MockTransport:
        def _h(req: httpx.Request) -> httpx.Response:
            captured.append(json.loads(req.content.decode("utf-8")))
            return httpx.Response(200, json=body)

        return httpx.MockTransport(_h)

    oai = OpenAICompatibleProvider(
        LlmProviderConfig(
            code="OAI",
            name="OAI",
            provider_type="OPENAI_COMPATIBLE",
            base_url="https://api.openai.com/v1",
            model_name="o4-mini",
            exec_mode="TEXT_ONLY",
            api_key="k",
        )
    )
    oai._resolver = lambda _h, _p: ["93.184.216.34"]  # type: ignore[attr-defined]
    oai._transport = _transport(  # type: ignore[attr-defined]
        {
            "choices": [{"message": {"content": '{"ok": true}'}}],
            "usage": {
                "prompt_tokens": 10,
                "completion_tokens": 20,
                "completion_tokens_details": {"reasoning_tokens": 12},
            },
        }
    )
    _, m_oai = oai.chat_completion([{"role": "user", "content": "hi"}], think_level="high")
    assert captured[-1]["reasoning_effort"] == "high"
    assert m_oai["thoughts_tokens"] == 12

    gem_pro = GeminiNativeProvider(
        LlmProviderConfig(
            code="GEM",
            name="GEM",
            provider_type="GEMINI",
            base_url="https://generativelanguage.googleapis.com",
            model_name="gemini-2.5-pro",
            exec_mode="TEXT_ONLY",
            api_key="k",
        )
    )
    assert gem_pro._thinking_budget("off") == 128
    assert gem_pro._thinking_budget("high") == 4096

    ant = AnthropicProvider(
        LlmProviderConfig(
            code="ANT",
            name="ANT",
            provider_type="ANTHROPIC",
            base_url="https://api.anthropic.com",
            model_name="claude-sonnet-4-5",
            exec_mode="TEXT_ONLY",
            api_key="k",
        )
    )
    ant._resolver = lambda _h, _p: ["93.184.216.34"]  # type: ignore[attr-defined]
    ant._transport = _transport(  # type: ignore[attr-defined]
        {
            "content": [{"type": "text", "text": '{"ok": true}'}],
            "usage": {"input_tokens": 15, "output_tokens": 25},
        }
    )
    ant.chat_completion([{"role": "user", "content": "hi"}], think_level="medium")
    assert captured[-1]["thinking"] == {"type": "enabled", "budget_tokens": 2048}
    assert "temperature" not in captured[-1]

    ol_calls: list[object] = []
    ol = OllamaLocalProvider(
        LlmProviderConfig(
            code="OL",
            name="OL",
            provider_type="OLLAMA_LOCAL",
            base_url="http://127.0.0.1:11434",
            model_name="qwen3:8b",
            exec_mode="TEXT_ONLY",
            allow_private_net=True,
        )
    )
    client = ol._make_client(local_privacy_mode=True)

    def _ol_h(req: httpx.Request) -> httpx.Response:
        b = json.loads(req.content.decode("utf-8"))
        ol_calls.append(b.get("think"))
        if b.get("think") == "medium":
            return httpx.Response(400, json={"error": "invalid think"})
        return httpx.Response(200, json={"message": {"content": '{"ok": true}'}, "done": True})

    client._transport = httpx.MockTransport(_ol_h)  # type: ignore[attr-defined]
    resp = client.chat(model="qwen3:8b", messages=[{"role": "user", "content": "hi"}], think="medium")
    assert ol_calls == ["medium", True]
    assert resp.content == '{"ok": true}'


def test_ask_question_forwards_thinking_level_and_respects_top_n_limit(analyst_env: dict[str, Any]) -> None:
    """Mục 1 & 2: thinking_level đi xuyên tới LLM client và Top-N limit=1 chỉ trả 1 dòng cả ở chat lẫn export."""
    import sqlite3

    from app.schemas.ai_analyst import AiAnalystAskDTO
    from app.services.ai_analyst import ask_question, delete_session, prepare_export_file

    op1 = analyst_env["op1"]
    sess_id = _create_demo_session(op1, "Phiên Top 1 & Thinking")

    class _CaptureThinkingClient(_FakeOllamaClient):
        def __init__(self, reply: str) -> None:
            super().__init__(reply)
            self.seen_think: list[Any] = []

        def chat(self, **kwargs: Any) -> Any:
            self.seen_think.append(kwargs.get("think"))
            return super().chat(**kwargs)

    top1_reply = (
        '{"intent":{"dimensions":[{"field_id":11}],"measures":[{"measure_id":21}],'
        '"sorts":[{"target_type":"MEASURE","id":21,"direction":"DESC"}],'
        '"visual_type":"TABLE","limit":1},'
        '"chart_spec":{"chart_type":"table","title":"Top 1 chi nhánh"},'
        '"summary":"Chi nhánh cao nhất."}'
    )
    client = _CaptureThinkingClient(top1_reply)
    res = ask_question(
        op1,
        AiAnalystAskDTO(session_id=sess_id, question="Top 1 chi nhánh doanh thu cao nhất?", thinking_level="high"),
        ollama_client=client,  # type: ignore[arg-type]
    )
    assert res.ok, res.message
    assert client.seen_think == ["high"]
    qdata = res.data["query_result"]
    assert qdata["total"] == 1
    assert len(qdata["rows"]) == 1

    msg_id = int(res.data["assistant_message"]["id"])
    exp = prepare_export_file(op1, msg_id, "xlsx")
    assert exp.ok, exp.message
    assert exp.data["file_name"] == f"ai_analyst_msg_{msg_id}.xlsx"
    assert op1.username in exp.data["file_path"]
    delete_session(op1, sess_id)

    # Kiểm tra sqlite3 vẫn bình thường (import không thừa)
    assert sqlite3.sqlite_version


def test_compile_sql_preview_oracle_dialect_and_rls_admin_bypass() -> None:
    """Mục 3: _compile_sql_preview đọc đúng model.data_source.db_type='ORACLE' và qua được RLS ORG_SCOPE_HOOK với Admin."""
    from app.schemas.semantic_query import SemanticQueryIntent
    from app.services.ai_analyst import _compile_sql_preview

    admin_ctx = Ctx(user_id=1, username="admin", full_name="Admin", roles=[Role.ADMIN])
    bundle = {
        "model": {"id": 10, "code": "DTP", "data_source": {"id": 2, "db_type": "ORACLE"}},
        "version": {"id": 100, "status": "ACTIVE"},
        "tables": [
            {
                "id": 1,
                "alias": "fact",
                "source_owner": "GMD_OWNER",
                "source_object": "FACT_SALES",
                "table_role": "FACT",
                "fields": [
                    {
                        "id": 11,
                        "table_id": 1,
                        "field_code": "BRANCH_NAME",
                        "source_column": "BRANCH_NAME",
                        "data_type": "STRING",
                        "field_role": "DIMENSION",
                        "is_visible": True,
                    },
                    {
                        "id": 14,
                        "table_id": 1,
                        "field_code": "AMOUNT",
                        "source_column": "AMOUNT",
                        "data_type": "NUMBER",
                        "field_role": "MEASURE_CANDIDATE",
                        "is_visible": True,
                    },
                ],
            }
        ],
        "relationships": [],
        "measures": [],
        "rls_policies": [
            {
                "id": 1,
                "table_id": 1,
                "column_name": "BRANCH_NAME",
                "policy_type": "ORG_SCOPE_HOOK",
                "scope_attr": "ORG_CODE",
                "admin_bypass": True,
                "is_active": True,
            }
        ],
    }
    intent = SemanticQueryIntent(
        model_version_id=100,
        dimensions=[{"field_id": 11}],
        measures=[{"field_id": 14, "aggregation": "SUM"}],
    )
    sql, _binds, _expl = _compile_sql_preview(bundle, intent, ctx=admin_ctx)
    assert "FETCH FIRST" in sql
    assert '"GMD_OWNER"."FACT_SALES"' in sql


def test_sample_dimension_values_respects_rls_and_restricted_sensitivity(analyst_env: dict[str, Any]) -> None:
    """Mục 5: sample_dimension_values lọc theo RLS OWNER_USERNAME, bỏ cột RESTRICTED và không rò cache giữa 2 user."""
    from app.services.ai_analyst import invalidate_ai_analyst_sample_cache, sample_dimension_values
    from tests.conftest import seed_perm_basics

    seed_perm_basics(analyst_env["engine"], {1: ["ADMIN"], 2: ["OPERATOR"], 3: ["OPERATOR"]})
    invalidate_ai_analyst_sample_cache()
    op1 = analyst_env["op1"]
    op2 = analyst_env["op2"]
    bundle = {
        "model": {"id": 10, "data_source_id": 1, "configured_data_source_id": 1},
        "version": {"id": 100, "status": "ACTIVE"},
        "tables": [
            {
                "id": 1,
                "alias": "fact",
                "source_object": "FACT_SALES_DEMO",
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
                        "is_filterable": True,
                        "sensitivity": "NORMAL",
                    },
                    {
                        "id": 15,
                        "table_id": 1,
                        "field_code": "SECRET_COL",
                        "source_column": "BRANCH_NAME",
                        "display_name": "Bí mật",
                        "data_type": "STRING",
                        "field_role": "DIMENSION",
                        "is_visible": True,
                        "is_filterable": True,
                        "sensitivity": "RESTRICTED",
                    },
                ],
            }
        ],
        "rls_policies": [
            {
                "id": 1,
                "table_id": 1,
                "column_name": "BRANCH_NAME",
                "policy_type": "OWNER_USERNAME",
                "admin_bypass": True,
                "is_active": True,
            }
        ],
    }
    # Không truyền ctx -> fail-closed trên bảng có RLS
    assert sample_dimension_values(bundle) == {}
    # Cột RESTRICTED (15) không bao giờ được sample; bảng lọc theo OWNER_USERNAME='op1' -> không thấy 'Hà Nội'/'Đà Nẵng'
    s_op1 = sample_dimension_values(bundle, ctx=op1)
    assert 15 not in s_op1
    assert s_op1 == {}
    # Admin được admin_bypass -> thấy dữ liệu đầy đủ, và không làm ô nhiễm cache của op2
    admin_ctx = Ctx(user_id=1, username="admin", full_name="Admin", roles=[Role.ADMIN])
    s_admin = sample_dimension_values(bundle, ctx=admin_ctx)
    assert 11 in s_admin and "Hà Nội" in s_admin[11]
    assert sample_dimension_values(bundle, ctx=op2) == {}


def test_verified_query_rbac_and_migration_0047_oracle_case_insensitive(analyst_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """Mục 4 & 5: chống user khác xóa/ghi đè Verified Query và kiểm tra migration 0047 với tên bảng lowercase kiểu Oracle."""
    import importlib
    from types import SimpleNamespace

    from app.schemas.ai_analyst import AiAnalystAskDTO
    from app.services.ai_analyst import (
        ask_question,
        delete_session,
        remove_verified_query,
        verify_analyst_message_query,
    )

    op1, op2 = analyst_env["op1"], analyst_env["op2"]
    sess_id = _create_demo_session(op1, "Phiên RBAC VerifiedQ")
    ask_res = ask_question(
        op1,
        AiAnalystAskDTO(session_id=sess_id, question="Doanh thu theo chi nhánh?"),
        ollama_client=_FakeOllamaClient(_FAKE_REPLY_OK),  # type: ignore[arg-type]
    )
    assert ask_res.ok
    msg_id = int(ask_res.data["assistant_message"]["id"])
    saved = verify_analyst_message_query(op1, msg_id)
    assert saved.ok
    vq_id = int(saved.data["verified_query_id"])

    # op2 không được xóa verified query do op1 tạo
    del_idor = remove_verified_query(op2, vq_id)
    assert not del_idor.ok and del_idor.code == ErrorCode.FORBIDDEN
    assert remove_verified_query(op1, vq_id).ok
    delete_session(op1, sess_id)

    # Kiểm tra migration 0047 với Oracle inspector trả tên bảng chữ thường
    mig = importlib.import_module("migrations.versions.0047_ai_analyst_verified_queries")
    added_cols: list[tuple[str, str]] = []

    class _FakeBatch:
        def __init__(self, tbl: str) -> None:
            self.tbl = tbl

        def __enter__(self) -> _FakeBatch:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def add_column(self, col: Any) -> None:
            added_cols.append((self.tbl, str(col.name)))

    monkeypatch.setattr(mig.op, "get_bind", lambda: object())
    monkeypatch.setattr(mig.op, "batch_alter_table", lambda tbl: _FakeBatch(tbl))
    monkeypatch.setattr(
        mig.sa,
        "inspect",
        lambda _b: SimpleNamespace(
            get_table_names=lambda: ["recon_ai_analyst_verified_q", "recon_rpt_model_field", "recon_rpt_model_measure"],
            get_columns=lambda _t: [{"name": "ID"}],
        ),
    )
    mig.upgrade()
    assert ("RECON_RPT_MODEL_FIELD", "AI_SYNONYMS") in added_cols
    assert ("RECON_RPT_MODEL_MEASURE", "AI_SYNONYMS") in added_cols


def test_matrix_totals_and_interactive_chip_reconfiguration(tmp_path: Path) -> None:
    """Matrix nhiều chỉ số: tổng ngang theo từng measure, tổng dọc cuối bảng, chip lọc measure & đổi Hàng/Cột + xuất Word/Excel in đậm."""
    from docx import Document

    from app.engine.ai_analyst_export import export_ai_analyst_docx, export_ai_analyst_xlsx
    from app.schemas.semantic_query import SemanticQueryIntent
    from app.services.ai_analyst import (
        _matrix_export_table,
        apply_matrix_chip_toggle,
        build_ai_analyst_matrix_preview,
    )

    columns = [
        {"name": "ORG_CODE", "label": "Đơn vị", "data_type": "STRING"},
        {"name": "CONT_SIZE", "label": "Kích cỡ", "data_type": "STRING"},
        {"name": "MONTH", "label": "Tháng", "data_type": "STRING"},
        {"name": "AMOUNT", "label": "Thành tiền", "data_type": "NUMBER"},
        {"name": "TEU", "label": "TEU", "data_type": "NUMBER"},
    ]
    rows = [
        {"ORG_CODE": "BDP", "CONT_SIZE": "20", "MONTH": "2026-01", "AMOUNT": 1000, "TEU": 2},
        {"ORG_CODE": "BDP", "CONT_SIZE": "20", "MONTH": "2026-02", "AMOUNT": 1500, "TEU": 3},
        {"ORG_CODE": "GML", "CONT_SIZE": "40", "MONTH": "2026-01", "AMOUNT": 2000, "TEU": 4},
    ]
    intent = SemanticQueryIntent.model_validate(
        {
            "model_version_id": 100,
            "dimensions": [{"field_id": 11}, {"field_id": 12}, {"field_id": 13, "date_part": "MONTH"}],
            "measures": [{"measure_id": 21}, {"measure_id": 22}],
            "visual_type": "MATRIX",
        }
    )

    # 1. Mặc định Tất cả chỉ số: tách riêng 2 cột tổng ngang cho Thành tiền và TEU (không cộng trộn VND + TEU)
    pivot_all, warn_all = build_ai_analyst_matrix_preview(columns, rows, intent)
    assert warn_all is None and pivot_all is not None
    assert pivot_all["sum_col_labels"] == ["Tổng cộng · Thành tiền", "Tổng cộng · TEU"]
    assert pivot_all["row_sums"] == [[2500, 5], [2000, 4]]
    assert pivot_all["col_sums"] == [3000, 6, 1500, 3]
    assert pivot_all["grand_sums"] == [4500, 9]

    # 2. Bấm chip chọn riêng measure 'TEU' (idx=1) và đổi chiều 'Đơn vị' (idx=0) sang Cột, 'Tháng' (idx=2) về Hàng
    opts = pivot_all["matrix_options"]
    opts = apply_matrix_chip_toggle(3, 2, opts, axis="measure", idx="1")
    opts = apply_matrix_chip_toggle(3, 2, opts, axis="col", idx="0")
    opts = apply_matrix_chip_toggle(3, 2, opts, axis="row", idx="2")
    assert opts == {"row_dims": [1, 2], "col_dims": [0], "measure_idx": 1}

    pivot_teu, _ = build_ai_analyst_matrix_preview(columns, rows, intent, matrix_options=opts)
    assert pivot_teu is not None
    assert pivot_teu["col_headers"] == ["BDP", "GML"]
    assert pivot_teu["sum_col_labels"] == ["Tổng cộng"]
    assert pivot_teu["grand_sums"] == [9]

    # 3. Xuất Word & Excel theo đúng cấu hình chip và kiểm tra in đậm dòng/cột Tổng cộng
    exp_qdata, _ = _matrix_export_table(columns, rows, intent, matrix_options=opts)
    assert exp_qdata is not None
    xlsx_p = export_ai_analyst_xlsx(
        tmp_path / "matrix_totals.xlsx",
        title="Ma trận TEU",
        question="TEU theo kích cỡ và đơn vị",
        summary="Tóm tắt",
        model_name="Doanh Thu",
        compiled_sql="SELECT 1",
        columns=exp_qdata["columns"],
        rows=exp_qdata["rows"],
    )
    docx_p = export_ai_analyst_docx(
        tmp_path / "matrix_totals.docx",
        title="Ma trận TEU",
        question="TEU theo kích cỡ và đơn vị",
        summary="Tóm tắt",
        model_name="Doanh Thu",
        compiled_sql="SELECT 1",
        columns=exp_qdata["columns"],
        rows=exp_qdata["rows"],
    )
    assert xlsx_p.exists() and docx_p.exists()
    doc = Document(str(docx_p))
    tbl = doc.tables[0]
    # Ô cột Tổng cộng của dòng dữ liệu đầu và ô dòng Tổng cộng cuối đều phải bold
    assert all(run.bold for run in tbl.cell(1, len(exp_qdata["columns"]) - 1).paragraphs[0].runs)
    assert all(run.bold for run in tbl.cell(len(exp_qdata["rows"]), 0).paragraphs[0].runs)


def test_timeout_400s_retry_503_thinking_auto_extra_config_and_clean_history() -> None:
    """Kiểm tra: mặc định timeout 400s, tự retry HTTP 503, tôn trọng extra_config.thinking_level khi UI=auto, tách thought parts và lọc sạch lịch sử lỗi."""
    import json

    import httpx

    from app.engine.ai_analyst_planner import _detect_needed_capabilities
    from app.engine.ocr_llm import GeminiNativeProvider, LlmProviderConfig
    from app.services.ai_analyst import (
        DEFAULT_AI_ANALYST_TIMEOUT_SEC,
        _build_clean_history_pairs,
        _instantiate_provider_row,
    )

    assert DEFAULT_AI_ANALYST_TIMEOUT_SEC == 400
    prov_client, _, _ = _instantiate_provider_row(
        {
            "ID": 2,
            "CODE": "GEMINI",
            "NAME": "GEMNINI API",
            "PROVIDER_TYPE": "GEMINI",
            "BASE_URL": "https://generativelanguage.googleapis.com/v1beta",
            "MODEL_NAME": "gemini-flash-latest",
            "EXEC_MODE": "TEXT_ONLY",
            "TIMEOUT_SEC": 60,
            "ALLOW_PRIVATE_NET": "N",
            "EXTRA_CONFIG_JSON": '{"thinking_level": "low"}',
        }
    )
    assert prov_client.config.timeout_sec == 400

    # Gemini: retry 2 lần HTTP 503 rồi thành công ở lần 3; think_level='auto' đọc extra_config.thinking_level='low' (budget=256); tách thought part khỏi JSON
    attempts = 0
    captured_bodies: list[dict[str, Any]] = []

    def _gem_handler(req: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        captured_bodies.append(json.loads(req.content.decode("utf-8")))
        if attempts < 3:
            return httpx.Response(503, text="The model is overloaded. Please try again later.")
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"thought": True, "text": "Phân tích trường ORG_CODE và INVOICE_DATE..."},
                                {"text": '{"intent_status":"READY","intent":{"dimensions":[{"field_id":1}]}}'},
                            ]
                        }
                    }
                ],
                "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 30, "thoughtsTokenCount": 42},
            },
        )

    gem = GeminiNativeProvider(
        LlmProviderConfig(
            code="GEMINI",
            name="GEMNINI API",
            provider_type="GEMINI",
            base_url="https://generativelanguage.googleapis.com/v1beta",
            model_name="gemini-flash-latest",
            timeout_sec=400,
            extra_config={"thinking_level": "low"},
        ),
        transport=httpx.MockTransport(_gem_handler),
        resolver=lambda _h, _p: ["142.250.199.10"],
    )
    raw_txt, metrics = gem.chat_completion([{"role": "user", "content": "Doanh thu?"}], think_level="auto")
    assert attempts == 3
    assert captured_bodies[-1]["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 256}
    assert raw_txt == '{"intent_status":"READY","intent":{"dimensions":[{"field_id":1}]}}'
    assert metrics["thinking_level"] == "low"
    assert metrics["thoughts_tokens"] == 42
    assert "ORG_CODE" in metrics["thoughts_preview"]

    # Lọc sạch lịch sử hội thoại: bỏ tin USER mồ côi của các lượt lỗi 503/timeout
    prev_msgs = [
        {"ROLE": "USER", "STATUS": "OK", "CONTENT": "Câu 1 thành công"},
        {"ROLE": "ASSISTANT", "STATUS": "OK", "CONTENT": "Trả lời 1"},
        {"ROLE": "USER", "STATUS": "OK", "CONTENT": "Câu 2 bị 503"},
        {"ROLE": "ASSISTANT", "STATUS": "ERROR", "CONTENT": "Lỗi HTTP 503"},
        {"ROLE": "USER", "STATUS": "OK", "CONTENT": "Câu 3 bị timeout"},
        {"ROLE": "ASSISTANT", "STATUS": "ERROR", "CONTENT": "Timeout 60s"},
    ]
    assert _build_clean_history_pairs(prev_msgs) == [
        {"role": "user", "content": "Câu 1 thành công"},
        {"role": "assistant", "content": "Trả lời 1"},
    ]

    # Câu hỏi tổng hợp thường không bị bơm nhầm having / rank_spec
    caps_simple = _detect_needed_capabilities("tổng hợp doanh thu theo từng chi nhánh và từng tháng trong năm 2026", None)
    assert "having" not in caps_simple
    assert "rank_spec" not in caps_simple
    caps_rank = _detect_needed_capabilities("top 3 khách hàng doanh thu cao nhất mỗi chi nhánh", None)
    assert "rank_spec" in caps_rank


def test_provider_sql_reviewer_option_default_false_and_pipeline_revision(
    analyst_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Option enable_sql_reviewer mac dinh False trong dang ky LLM; khi bat se chay Planner + SQL Reviewer."""
    import json

    from app.engine.ocr_llm import BaseLLMProvider, LlmPingResult, LlmProviderConfig
    from app.schemas.ocr import OcrProviderCreateDTO, OcrProviderUpdateDTO
    from app.services import ai_analyst as analyst_svc
    from app.services import perm as perm_svc
    from app.services.ocr_studio import create_ocr_provider, update_ocr_provider

    monkeypatch.setattr(
        perm_svc,
        "effective_menus",
        lambda ctx, engine=None: {"ai_analyst", "report_center", "ocr_documents"},
    )
    perm_svc.clear_perm_cache()
    eng = analyst_env["engine"]
    admin_ctx = Ctx(user_id=99001, username="admin", full_name="Admin", roles=("ADMIN",), is_admin=True)

    # 1) Dang ky LLM Provider moi -> enable_sql_reviewer mac dinh False.
    res_new = create_ocr_provider(
        admin_ctx,
        OcrProviderCreateDTO(
            code="OPENAI_REVIEW_TEST",
            name="OpenAI Test",
            provider_type="OPENAI_COMPATIBLE",
            base_url="https://api.example.com/v1",
            model_name="gpt-4o-mini",
        ),
        engine=eng,
    )
    assert res_new.ok and isinstance(res_new.data, dict)
    pv_id = int(res_new.data["id"])
    assert res_new.data["enable_sql_reviewer"] is False

    # Cap nhat bat enable_sql_reviewer = True.
    res_upd = update_ocr_provider(
        admin_ctx,
        pv_id,
        OcrProviderUpdateDTO(enable_sql_reviewer=True),
        engine=eng,
    )
    assert res_upd.ok and isinstance(res_upd.data, dict)
    assert res_upd.data["enable_sql_reviewer"] is True

    # list_ollama_models_for_analyst phai tra co enable_sql_reviewer=True.
    res_list = analyst_svc.list_ollama_models_for_analyst(admin_ctx, ollama_client=_FakeOllamaClient("{}"))  # type: ignore[arg-type]
    assert res_list.ok and isinstance(res_list.data, dict)
    choice = next(c for c in res_list.data["choices"] if c["value"] == f"provider:{pv_id}")
    assert choice["enable_sql_reviewer"] is True

    # Them du lieu nhieu dong cho Ha Noi: 100 + 80 = 180 (> 150 nhung moi dong <= 150).
    with eng.begin() as conn:
        conn.exec_driver_sql("INSERT INTO FACT_SALES_DEMO (ID, BRANCH_NAME, AMOUNT) VALUES (3, 'Hà Nội', 80)")

    class _SeqFakeProvider(BaseLLMProvider):
        def __init__(self, replies: list[str], *, enable_reviewer: bool) -> None:
            super().__init__(
                LlmProviderConfig(
                    code="SEQ_TEST",
                    name="Seq Test",
                    provider_type="OPENAI_COMPATIBLE",
                    base_url="https://api.example.com/v1",
                    model_name="seq-model",
                    extra_config={"enable_sql_reviewer": enable_reviewer},
                )
            )
            self._replies = list(replies)
            self.call_count = 0

        def extract(self, prompt: Any, *, images_b64: list[str] | None = None) -> dict[str, Any]:
            return {}

        def ping(self) -> LlmPingResult:
            return LlmPingResult(ok=True, latency_ms=1, message="ok")

        def chat_completion(
            self,
            messages: list[dict[str, str]],
            *,
            temperature: float = 0.1,
            max_tokens: int = 800,
            think_level: Any = None,
        ) -> tuple[str, dict[str, Any]]:
            self.call_count += 1
            return self._replies.pop(0), {"prompt_tokens": 100, "eval_tokens": 40}

    sess = analyst_svc.create_session(
        admin_ctx,
        {"title": "Test SQL Reviewer", "model_id": 10, "model_version_id": 100, "ollama_model": f"provider:{pv_id}"},
    )
    assert sess.ok and isinstance(sess.data, dict)
    sess_id = int(sess.data["id"])

    # Planner ban dau dat nham AMOUNT > 150 vao WHERE (bo sot Ha Noi 100+80=180).
    planner_wrong_where = json.dumps(
        {
            "intent_status": "READY",
            "intent": {
                "dimensions": [{"field_id": 11}],
                "measures": [{"field_id": 12, "aggregation": "SUM"}],
                "filters": [{"field_id": 12, "operator": ">", "value": 150}],
                "visual_type": "TABLE",
            },
            "chart_spec": {"chart_type": "table", "title": "Chi nhánh > 150"},
            "summary": "Chi nhánh có tổng > 150.",
        },
        ensure_ascii=False,
    )
    reviewer_fix_having = json.dumps(
        {
            "approved": False,
            "reason": "Chuyển lọc tổng tiền > 150 từ WHERE sang HAVING SUM.",
            "issues": ["Lọc WHERE AMOUNT > 150 bỏ sót nhóm có nhiều dòng cộng lại > 150"],
            "revised_intent": {
                "dimensions": [{"field_id": 11}],
                "measures": [{"field_id": 12, "aggregation": "SUM"}],
                "filters": [],
                "having": [{"field_id": 12, "aggregation": "SUM", "operator": ">", "value": 150}],
                "sorts": [{"target_type": "MEASURE", "id": 12, "direction": "DESC"}],
                "visual_type": "TABLE",
            },
        },
        ensure_ascii=False,
    )

    # 2a) Khi enable_sql_reviewer=False: chi goi 1 lan LLM, khong co buoc sql_expert_review.
    prov_off = _SeqFakeProvider([planner_wrong_where], enable_reviewer=False)
    monkeypatch.setattr(
        analyst_svc,
        "_build_llm_client_with_fallback",
        lambda sel, timeout_override=None: (prov_off, "Seq Test", False, None),
    )
    res_off = analyst_svc.ask_question(admin_ctx, {"session_id": sess_id, "question": "Chi nhánh có tiền > 150"})
    assert res_off.ok and isinstance(res_off.data, dict)
    assert prov_off.call_count == 1
    assert "HAVING" not in str(res_off.data["assistant_message"]["compiled_sql"])
    assert not any(st.get("key") == "sql_expert_review" for st in (res_off.data["assistant_message"]["trace"] or {}).get("steps") or [])

    # 2b) Khi enable_sql_reviewer=True: goi 2 lan LLM (Planner + SQL Reviewer), sua sang HAVING SUM va tra du 2 chi nhanh (Da Nang 250, Ha Noi 180).
    prov_on = _SeqFakeProvider([planner_wrong_where, reviewer_fix_having], enable_reviewer=True)
    monkeypatch.setattr(
        analyst_svc,
        "_build_llm_client_with_fallback",
        lambda sel, timeout_override=None: (prov_on, "Seq Test", False, None),
    )
    res_on = analyst_svc.ask_question(admin_ctx, {"session_id": sess_id, "question": "Chi nhánh có tiền > 150"})
    assert res_on.ok and isinstance(res_on.data, dict)
    assert prov_on.call_count == 2
    assert "HAVING SUM(" in str(res_on.data["assistant_message"]["compiled_sql"])
    steps_on = (res_on.data["assistant_message"]["trace"] or {}).get("steps") or []
    assert any(st.get("key") == "sql_expert_review" and st.get("status") == "OK" for st in steps_on)
    rows_on = res_on.data["query_result"]["rows"]
    assert [(r["BRANCH_NAME"], r["AMOUNT"]) for r in rows_on] == [("Đà Nẵng", 250), ("Hà Nội", 180)]


def test_huong_b_skips_pre_llm_sample_scan_and_preserves_chart_prefetch_cache(
    analyst_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Huong B: ask_question khong quet sample_dimension_values; cache chart_prefetch_rows duoc giu khi chuyen trang/chart."""
    import json

    from app.services import ai_analyst as analyst_svc

    admin_ctx = analyst_env["admin"]
    sample_calls: list[Any] = []
    monkeypatch.setattr(analyst_svc, "sample_dimension_values", lambda *a, **kw: sample_calls.append(1) or {})

    reply = json.dumps(
        {
            "intent_status": "READY",
            "intent": {
                "dimensions": [{"field_id": 11}],
                "measures": [{"field_id": 12, "aggregation": "SUM"}],
                "visual_type": "TABLE",
            },
            "chart_spec": {"chart_type": "table", "title": "Doanh thu"},
            "summary": "OK",
        },
        ensure_ascii=False,
    )
    sess = analyst_svc.create_session(
        admin_ctx,
        {"title": "Test Huong B", "model_id": 10, "model_version_id": 100, "ollama_model": "qwen2.5:7b"},
    )
    assert sess.ok and isinstance(sess.data, dict)
    ask_res = analyst_svc.ask_question(
        admin_ctx,
        {"session_id": int(sess.data["id"]), "question": "Doanh thu theo chi nhánh"},
        ollama_client=_FakeOllamaClient(reply),  # type: ignore[arg-type]
    )
    assert ask_res.ok and isinstance(ask_res.data, dict)
    assert sample_calls == []
    prompt_sent = (ask_res.data["assistant_message"]["trace"] or {}).get("llm_input_preview") or ""
    assert "samples:" not in prompt_sent

    mid = int(ask_res.data["assistant_message"]["id"])
    analyst_svc._cache_live_query_result(
        mid,
        admin_ctx.username,
        {"columns": [], "rows": [{"BRANCH_NAME": "A"}], "chart_prefetch_rows": [{"BRANCH_NAME": "A"}, {"BRANCH_NAME": "B"}]},
    )
    # Ghi de bang ket qua phan trang (khong co chart_prefetch_rows) -> van phai giu nguyen chart_prefetch_rows.
    analyst_svc._cache_live_query_result(mid, admin_ctx.username, {"columns": [], "rows": [{"BRANCH_NAME": "B"}], "page": 2})
    cached = analyst_svc.get_cached_query_result(mid, admin_ctx.username)
    assert cached is not None
    assert cached["page"] == 2
    assert len(cached["chart_prefetch_rows"]) == 2


def test_model_sample_questions_crud_audit_and_preserves_field_cfg(analyst_env: dict[str, Any]) -> None:
    """Khai báo câu hỏi mẫu theo model_id: lưu/đọc/dedup/audit log và không ghi đè mất allowed_field_codes."""
    from sqlalchemy import select

    from app.db.metadata import recon_audit_log
    from app.schemas.ai_analyst import DEFAULT_AI_ANALYST_SAMPLE_QUESTIONS
    from app.services import ai_analyst as analyst_svc

    admin_ctx = analyst_env["admin"]

    # 1. Mặc định trả về danh sách gợi ý chuẩn và is_custom=False
    r_init = analyst_svc.get_model_sample_questions_cfg(admin_ctx, 10)
    assert r_init.ok and isinstance(r_init.data, dict)
    assert r_init.data["is_custom"] is False
    assert r_init.data["questions"] == list(DEFAULT_AI_ANALYST_SAMPLE_QUESTIONS)

    # 2. Lưu câu hỏi mẫu tùy chỉnh (khử trùng lặp không phân biệt hoa thường & bỏ khoảng trắng thừa)
    r_save = analyst_svc.save_model_sample_questions_cfg(
        admin_ctx,
        {
            "model_id": 10,
            "questions": [
                "  Tổng doanh thu theo chi nhánh Q4  ",
                "tổng doanh thu theo chi nhánh q4",
                "",
                "Top 10 hóa đơn vượt 200 triệu",
            ],
        },
    )
    assert r_save.ok and isinstance(r_save.data, dict)
    assert r_save.data["is_custom"] is True
    assert r_save.data["questions"] == [
        "Tổng doanh thu theo chi nhánh Q4",
        "Top 10 hóa đơn vượt 200 triệu",
    ]

    # Kiểm tra audit log
    with analyst_env["engine"].connect() as conn:
        audit_actions = [
            str(row[0])
            for row in conn.execute(
                select(recon_audit_log.c.ACTION).where(recon_audit_log.c.ENTITY_ID == "10")
            ).fetchall()
        ]
    assert "AI_ANALYST_SAVE_SAMPLE_QUESTIONS" in audit_actions

    # 3. Lưu rồi xóa cấu hình trường LLM -> KHÔNG được làm mất câu hỏi mẫu đã lưu
    f_set = analyst_svc.save_model_ai_fields_config(
        admin_ctx, {"model_id": 10, "field_codes": ["BRANCH_NAME"]}
    )
    assert f_set.ok
    f_clear = analyst_svc.save_model_ai_fields_config(
        admin_ctx, {"model_id": 10, "field_codes": []}
    )
    assert f_clear.ok
    r_after_fields_clear = analyst_svc.get_model_sample_questions_cfg(admin_ctx, 10)
    assert r_after_fields_clear.ok and isinstance(r_after_fields_clear.data, dict)
    assert r_after_fields_clear.data["is_custom"] is True
    assert r_after_fields_clear.data["questions"] == [
        "Tổng doanh thu theo chi nhánh Q4",
        "Top 10 hóa đơn vượt 200 triệu",
    ]

    # 4. Đặt lại trường LLM rồi khôi phục mặc định câu hỏi mẫu -> KHÔNG làm mất trường LLM đã chọn
    f_set2 = analyst_svc.save_model_ai_fields_config(
        admin_ctx, {"model_id": 10, "field_codes": ["BRANCH_NAME"]}
    )
    assert f_set2.ok
    r_reset = analyst_svc.save_model_sample_questions_cfg(admin_ctx, {"model_id": 10, "questions": []})
    assert r_reset.ok and isinstance(r_reset.data, dict)
    assert r_reset.data["is_custom"] is False
    assert r_reset.data["questions"] == list(DEFAULT_AI_ANALYST_SAMPLE_QUESTIONS)

    f_after_reset = analyst_svc.get_model_ai_fields_config(admin_ctx, 10, 100)
    assert f_after_reset.ok and isinstance(f_after_reset.data, dict)
    assert f_after_reset.data["selected_codes"] == ["BRANCH_NAME"]


def test_ai_analyst_provider_fallback_models_in_planner_and_sql_reviewer(
    analyst_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Provider cấu hình fallback_models: hết limit 429 ở Planner và SQL Reviewer đều nhảy tuần tự + giữ cooldown."""
    import json
    from unittest.mock import patch

    import httpx

    from app.core.crypto import encrypt_secret
    from app.core.time import utc_now_naive
    from app.db.metadata import recon_ocr_provider
    from app.engine.ocr_llm import clear_model_cooldowns, is_model_rate_limited
    from app.services import ai_analyst as analyst_svc

    clear_model_cooldowns()
    eng = analyst_env["engine"]
    admin_ctx = analyst_env["admin"]
    now = utc_now_naive()

    with eng.begin() as conn:
        r_pv = conn.execute(
            recon_ocr_provider.insert().values(
                CODE="GEM_AI_FB",
                NAME="Gemini AI Analyst",
                PROVIDER_TYPE="GEMINI",
                BASE_URL="https://generativelanguage.googleapis.com/v1beta",
                MODEL_NAME="gemini-2.5-flash",
                EXEC_MODE="TEXT_ONLY",
                API_KEY_ENC=encrypt_secret("secret-gem-key"),
                TIMEOUT_SEC=60,
                PRIORITY=1,
                ALLOW_PRIVATE_NET="N",
                EXTRA_CONFIG_JSON={
                    "thinking_level": "auto",
                    "enable_sql_reviewer": True,
                    "fallback_models": ["gemini-2.5-flash-lite", "gemini-2.0-flash"],
                },
                IS_DEFAULT="N",
                IS_ACTIVE="Y",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_BY="admin",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )
        pv_id = int(r_pv.inserted_primary_key[0])

    # Tạo phiên dùng provider:<id>
    sess = analyst_svc.create_session(
        admin_ctx,
        {"title": "Test Fallback Models", "model_id": 10, "model_version_id": 100, "ollama_model": f"provider:{pv_id}"},
    )
    assert sess.ok and isinstance(sess.data, dict)
    sess_id = int(sess.data["id"])

    planner_json = json.dumps(
        {
            "intent_status": "READY",
            "intent": {
                "dimensions": [{"field_id": 11}],
                "measures": [{"field_id": 12, "aggregation": "SUM"}],
                "visual_type": "TABLE",
            },
            "chart_spec": {"chart_type": "table", "title": "Doanh thu"},
            "summary": "OK",
        },
        ensure_ascii=False,
    )
    reviewer_json = json.dumps(
        {"approved": True, "issues": [], "reason": "SQL hợp lệ"},
        ensure_ascii=False,
    )

    # Kịch bản:
    # - Planner call 1 (gemini-2.5-flash) -> 429
    # - Planner call 2 (gemini-2.5-flash-lite) -> 200 OK
    # - SQL Reviewer call 1 (tiếp tục trên gemini-2.5-flash-lite) -> 429
    # - SQL Reviewer call 2 (nhảy tiếp sang gemini-2.0-flash) -> 200 OK
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        body_str = request.content.decode("utf-8", errors="ignore")
        is_reviewer_req = "Chuyên gia SQL Reviewer" in body_str
        calls.append(url)
        if "gemini-2.5-flash:" in url:
            return httpx.Response(429, json={"error": {"message": "Quota exceeded"}})
        if "gemini-2.5-flash-lite:" in url:
            if not is_reviewer_req:
                return httpx.Response(
                    200,
                    json={"candidates": [{"content": {"parts": [{"text": planner_json}]}}]},
                )
            return httpx.Response(429, json={"error": {"message": "Rate limit exceeded"}})
        reply_txt = reviewer_json if is_reviewer_req else planner_json
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": reply_txt}]}}]},
        )

    transport = httpx.MockTransport(handler)
    orig_build = analyst_svc.build_llm_provider
    monkeypatch.setattr(
        analyst_svc,
        "build_llm_provider",
        lambda cfg, **kw: orig_build(cfg, transport=transport, **{k: v for k, v in kw.items() if k != "transport"}),
    )

    with patch("app.engine.ocr_llm.validate_url", return_value="https://generativelanguage.googleapis.com"):
        res = analyst_svc.ask_question(admin_ctx, {"session_id": sess_id, "question": "Doanh thu theo chi nhánh"})

    assert res.ok and isinstance(res.data, dict)
    assert len(calls) == 4
    assert "gemini-2.5-flash:" in calls[0]
    assert "gemini-2.5-flash-lite:" in calls[1]
    assert "gemini-2.5-flash-lite:" in calls[2]
    assert "gemini-2.0-flash:" in calls[3]
    assert is_model_rate_limited("GEM_AI_FB", "gemini-2.5-flash") is True
    assert is_model_rate_limited("GEM_AI_FB", "gemini-2.5-flash-lite") is True

    asst = res.data["assistant_message"]
    trace = asst["trace"] or {}
    assert "gemini-2.0-flash" in str(trace.get("llm_model") or "")
    assert any(st.get("key") == "fallback_provider" for st in trace.get("steps") or [])
    assert any("gemini-2.0-flash" in w for w in trace.get("warnings") or [])

    # Câu hỏi tiếp theo: bỏ qua luôn 2 model đang cooldown, gọi thẳng gemini-2.0-flash (chỉ 2 HTTP calls cho Planner + Reviewer)!
    calls_before = len(calls)
    with patch("app.engine.ocr_llm.validate_url", return_value="https://generativelanguage.googleapis.com"):
        res2 = analyst_svc.ask_question(admin_ctx, {"session_id": sess_id, "question": "Doanh thu theo chi nhánh lần 2"})
    assert res2.ok
    new_calls = calls[calls_before:]
    assert len(new_calls) == 2
    assert all("gemini-2.0-flash:" in u for u in new_calls)
    clear_model_cooldowns()




