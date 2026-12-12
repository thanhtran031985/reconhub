"""Unit tests Bước 2 — Engine Telemetry Masking, Repo, Service RBAC/Anti-IDOR & Hooks (TDD)."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, select

from app.core.context import Ctx, Role
from app.db.metadata import (
    metadata,
    recon_audit_log,
    recon_data_source,
    recon_notification,
    recon_role,
    recon_rpt_model,
    recon_rpt_model_field,
    recon_rpt_model_measure,
    recon_rpt_model_table,
    recon_rpt_model_ver,
    recon_support_attachment,
    recon_support_ticket,
    recon_sys_event_log,
    recon_user,
    recon_user_role,
)
from app.schemas.errors import ErrorCode
from app.schemas.ops_incident import (
    OpsAttachmentUploadDTO,
    OpsClientErrorDTO,
    OpsSupportTicketCreateDTO,
    OpsSysEventFilterDTO,
    OpsTicketCommentDTO,
    OpsTicketEscalateDTO,
    OpsTicketTriageDTO,
)
from app.services import service

PNG_SAMPLE = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"0" * 32
JPEG_SAMPLE = b"\xff\xd8\xff\xe0" + b"0" * 32
WEBP_SAMPLE = b"RIFF\x18\x00\x00\x00WEBP" + b"0" * 24


@dataclass
class _FakeChatResp:
    content: str
    model: str = "qwen2.5:7b"
    total_duration_ms: int = 45


class _FakeOllamaClient:
    def __init__(self, reply_json: str) -> None:
        self._reply = reply_json

    def chat(self, **kwargs: Any) -> _FakeChatResp:
        return _FakeChatResp(content=self._reply)

    def list_installed_models(self) -> list[Any]:
        return []


@pytest.fixture()
def ops_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db_path = tmp_path / "test_ops.db"
    eng = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    metadata.create_all(eng)
    now = pytest.importorskip("app.core.time").utc_now_naive()

    with eng.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE FACT_SALES_DEMO (ID INTEGER PRIMARY KEY, BRANCH_NAME TEXT, AMOUNT INTEGER)"
        )
        conn.exec_driver_sql(
            "INSERT INTO FACT_SALES_DEMO (ID, BRANCH_NAME, AMOUNT) VALUES (1, 'Hà Nội', 100), (2, 'Đà Nẵng', 250)"
        )
        for uid, uname, fname in (
            (1, "admin", "Quản trị viên"),
            (2, "op1", "Operator 1"),
            (3, "op2", "Operator 2"),
        ):
            conn.execute(
                recon_user.insert().values(
                    ID=uid,
                    USERNAME=uname,
                    FULL_NAME=fname,
                    PASSWORD_HASH="x",
                    IS_ACTIVE="Y",
                    CREATED_BY="admin",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        conn.execute(
            recon_role.insert().values(
                ID=1,
                CODE="ADMIN",
                NAME="Quản trị viên",
                IS_SYSTEM="Y",
                IS_ACTIVE="Y",
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_BY="system",
                UPDATED_AT=now,
            )
        )
        conn.execute(
            recon_role.insert().values(
                ID=2,
                CODE="OPERATOR",
                NAME="Người vận hành",
                IS_SYSTEM="Y",
                IS_ACTIVE="Y",
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_BY="system",
                UPDATED_AT=now,
            )
        )
        conn.execute(
            recon_user_role.insert().values(
                USER_ID=1, ROLE_ID=1, ASSIGNED_BY="system", ASSIGNED_AT=now, CREATED_AT=now
            )
        )
        conn.execute(
            recon_user_role.insert().values(
                USER_ID=2, ROLE_ID=2, ASSIGNED_BY="system", ASSIGNED_AT=now, CREATED_AT=now
            )
        )
        conn.execute(
            recon_user_role.insert().values(
                USER_ID=3, ROLE_ID=2, ASSIGNED_BY="system", ASSIGNED_AT=now, CREATED_AT=now
            )
        )
        from app.services.lookup import ensure_default_lookup_data

        ensure_default_lookup_data(conn)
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
    import app.services.lookup as lookup_svc
    import app.services.ops_incident as ops_svc
    import app.services.perm as perm_svc
    import app.services.semantic_model as sm_svc
    import app.services.semantic_query as sq_svc
    from app.core.config import get_settings

    sq_svc.invalidate_semantic_query_cache()
    perm_svc.clear_perm_cache()
    monkeypatch.setattr(db_engine, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(ops_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(lookup_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(ai_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(sm_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(sq_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(perm_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(perm_svc, "effective_menus", lambda ctx, engine=None: {"ops_incidents", "ai_analyst"})

    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    settings = get_settings()
    monkeypatch.setattr(settings, "RECON_STORAGE_DIR", str(storage_dir))

    return {
        "engine": eng,
        "storage_dir": storage_dir,
        "admin": Ctx(user_id=1, username="admin", full_name="Quản trị viên", roles=[Role.ADMIN]),
        "op1": Ctx(user_id=2, username="op1", full_name="Operator 1", roles=[Role.OPERATOR]),
        "op2": Ctx(user_id=3, username="op2", full_name="Operator 2", roles=[Role.OPERATOR]),
    }


def test_ops_telemetry_masking_fingerprint_and_magic_bytes() -> None:
    from app.engine.ops_telemetry import (
        compute_error_fingerprint,
        mask_sensitive_payload,
        mask_sensitive_text,
        validate_image_magic_bytes,
    )

    masked = mask_sensitive_payload(
        {
            "username": "op1",
            "password": "myTopSecretPassword",
            "nested": {"fernet_key": "abc123", "Authorization": "Bearer secret_jwt_token"},
            "items": [{"api_key": "key999", "ok": "visible"}],
        }
    )
    assert masked["username"] == "op1"
    assert masked["password"] == "***"
    assert masked["nested"]["fernet_key"] == "***"
    assert masked["nested"]["Authorization"] == "***"
    assert masked["items"][0]["api_key"] == "***"
    assert masked["items"][0]["ok"] == "visible"

    raw_trace = (
        "Failed connecting oracle+oracledb://recon_user:SuperPass99@10.0.0.5:1521/ORCL\n"
        "Authorization: Bearer tok_xyz_123"
    )
    clean_trace = mask_sensitive_text(raw_trace)
    assert "SuperPass99" not in clean_trace
    assert "tok_xyz_123" not in clean_trace
    assert "***" in clean_trace

    fp1 = compute_error_fingerprint("SERVICE_ERROR", "RuntimeError: failed request d8b303ada8ef at 12:00:01")
    fp2 = compute_error_fingerprint("SERVICE_ERROR", "RuntimeError: failed request aa11bb22cc33 at 19:55:22")
    assert fp1 == fp2
    assert len(fp1) == 64

    mime_png, ext_png = validate_image_magic_bytes("bug.png", PNG_SAMPLE)
    assert mime_png == "image/png" and ext_png == ".png"
    mime_jpg, ext_jpg = validate_image_magic_bytes("bug.JPG", JPEG_SAMPLE)
    assert mime_jpg == "image/jpeg" and ext_jpg == ".jpg"
    mime_webp, ext_webp = validate_image_magic_bytes("bug.webp", WEBP_SAMPLE)
    assert mime_webp == "image/webp" and ext_webp == ".webp"

    with pytest.raises(ValueError):
        validate_image_magic_bytes("evil.png", b"<script>alert(1)</script>")


def test_service_exception_auto_records_event_and_dedups(ops_env: dict[str, Any]) -> None:
    from app.services.ops_incident import get_system_event_detail, list_system_events

    @service
    def _boom_service(ctx: Ctx) -> dict[str, Any]:
        raise RuntimeError("oracle+oracledb://scott:tigerSecret@dbhost:1521/PROD failed")

    res1 = _boom_service(ops_env["op1"])
    assert not res1.ok
    assert res1.code == ErrorCode.INTERNAL_ERROR
    req_id1 = (res1.details or {}).get("request_id")
    assert isinstance(req_id1, str) and len(req_id1) == 12

    res2 = _boom_service(ops_env["op1"])
    assert not res2.ok

    # Operator bị chặn xem Tab Nhật ký hệ thống
    op_list = list_system_events(ops_env["op1"], OpsSysEventFilterDTO(search=req_id1))
    assert not op_list.ok
    assert op_list.code == ErrorCode.FORBIDDEN

    # Admin tra được theo mã tham chiếu cuối cùng và thấy occurrence_count = 2 + stacktrace đã che password
    req_id2 = (res2.details or {}).get("request_id")
    adm_list = list_system_events(ops_env["admin"], OpsSysEventFilterDTO(search=req_id2))
    assert adm_list.ok
    assert len(adm_list.data["items"]) == 1
    row = adm_list.data["items"][0]
    assert row["occurrence_count"] == 2
    assert row["event_type"] == "SERVICE_ERROR"

    detail = get_system_event_detail(ops_env["admin"], row["id"])
    assert detail.ok
    stack = detail.data["stacktrace_masked"] or ""
    assert "tigerSecret" not in stack
    assert "***" in stack


def test_ai_analyst_run_auto_syncs_to_sys_event_log(ops_env: dict[str, Any]) -> None:
    from app.schemas.ai_analyst import AiAnalystAskDTO, AiAnalystSessionCreateDTO
    from app.services.ai_analyst import ask_question, create_session
    from app.services.ops_incident import list_system_events

    fake_json = (
        '{"intent":{"dimensions":[{"field_id":11}],"measures":[{"measure_id":21}],'
        '"filters":[],"sorts":[],"visual_type":"BAR","limit":20},'
        '"chart_spec":{"chart_type":"bar","title":"DT","x_field":"BRANCH_NAME","y_fields":["TOTAL_AMOUNT"]},'
        '"summary":"Đà Nẵng đạt 250."}'
    )
    sess = create_session(
        ops_env["op1"],
        AiAnalystSessionCreateDTO(title="AI Log", model_id=10, model_version_id=100, ollama_model="qwen2.5:7b"),
    )
    assert sess.ok
    ask = ask_question(
        ops_env["op1"],
        AiAnalystAskDTO(session_id=sess.data["id"], question="Doanh thu từng chi nhánh?"),
        ollama_client=_FakeOllamaClient(fake_json),
    )
    assert ask.ok, ask.message

    events = list_system_events(ops_env["admin"], OpsSysEventFilterDTO(event_type="AI_RUN"))
    assert events.ok
    assert len(events.data["items"]) >= 1
    ev = events.data["items"][0]
    assert ev["user_name"] == "op1"
    assert "Doanh thu" in (ev["question_text"] or "")
    assert "Đà Nẵng" in (ev["answer_text"] or "")
    assert ev["duration_ms"] is not None
    assert ev["ai_msg_id"] is not None


def test_support_ticket_upload_anti_idor_escalate_triage_and_audit(ops_env: dict[str, Any]) -> None:
    from app.services.ops_incident import (
        add_ticket_comment,
        create_support_ticket,
        escalate_event_to_ticket,
        get_support_attachment_for_download,
        get_support_ticket_detail,
        list_support_tickets,
        record_client_error,
        triage_support_ticket,
    )

    eng = ops_env["engine"]

    # Spoofed image bị từ chối bằng magic bytes
    bad_upload = create_support_ticket(
        ops_env["op1"],
        OpsSupportTicketCreateDTO(
            title="Lỗi upload giả",
            description="Thử gửi script html dưới tên png",
            attachments=[
                OpsAttachmentUploadDTO(
                    file_name="bad.png",
                    content_base64=base64.b64encode(b"<html>fake</html>").decode("ascii"),
                )
            ],
        ),
    )
    assert not bad_upload.ok
    assert bad_upload.code == ErrorCode.OPS_INVALID_ATTACHMENT

    # op1 tạo phiếu hợp lệ kèm ảnh PNG thật & page_path + request_id
    created = create_support_ticket(
        ops_env["op1"],
        OpsSupportTicketCreateDTO(
            title="Nút xuất Excel bị lỗi timeout",
            description="Bấm nút Xuất Excel trên màn AI Analyst báo lỗi d8b303ada8ef.",
            priority="P2",
            page_path="/ai-analyst",
            browser_info="1440x900",
            request_id="d8b303ada8ef",
            attachments=[
                OpsAttachmentUploadDTO(
                    file_name="man_hinh_loi.png",
                    content_base64=base64.b64encode(PNG_SAMPLE).decode("ascii"),
                )
            ],
        ),
    )
    assert created.ok, created.message
    ticket_id = int(created.data["id"])
    assert created.data["ticket_code"].startswith("INC-")
    att_id = int(created.data["attachments"][0]["id"])

    # Anti-IDOR: op2 KHÔNG xem được danh sách phiếu của op1, chi tiết, comment hay tải ảnh
    op2_list = list_support_tickets(ops_env["op2"])
    assert op2_list.ok
    assert all(t["id"] != ticket_id for t in op2_list.data["items"])
    assert get_support_ticket_detail(ops_env["op2"], ticket_id).code == ErrorCode.FORBIDDEN
    assert (
        add_ticket_comment(ops_env["op2"], OpsTicketCommentDTO(ticket_id=ticket_id, body="Xem trộm")).code
        == ErrorCode.FORBIDDEN
    )
    assert get_support_attachment_for_download(ops_env["op2"], att_id).code == ErrorCode.FORBIDDEN

    # op1 (chủ phiếu) tải ảnh được và không thể tự triage
    dl_op1 = get_support_attachment_for_download(ops_env["op1"], att_id)
    assert dl_op1.ok
    assert dl_op1.data["mime_type"] == "image/png"
    assert Path(dl_op1.data["abs_path"]).exists()

    triage_forbidden = triage_support_ticket(
        ops_env["op1"],
        OpsTicketTriageDTO(ticket_id=ticket_id, team_code="AI", status="TRIAGED", expected_row_version=1),
    )
    assert triage_forbidden.code == ErrorCode.FORBIDDEN

    # Admin triage sai expected_row_version -> STALE_DATA
    stale = triage_support_ticket(
        ops_env["admin"],
        OpsTicketTriageDTO(ticket_id=ticket_id, team_code="AI", status="TRIAGED", expected_row_version=99),
    )
    assert stale.code == ErrorCode.STALE_DATA

    # Admin phân Team AI, giao cho op1 (user_id=2), ghi Root Cause + Fix Guide -> audit + notify_user
    triaged = triage_support_ticket(
        ops_env["admin"],
        OpsTicketTriageDTO(
            ticket_id=ticket_id,
            team_code="AI",
            priority="P1",
            status="IN_PROGRESS",
            assignee_user_id=2,
            root_cause="Timeout Ollama vượt 180s khi nạp schema lớn.",
            fix_guide="Giảm field gửi LLM hoặc tăng timeout cấu hình.",
            expected_row_version=1,
        ),
    )
    assert triaged.ok, triaged.message
    assert triaged.data["team_code"] == "AI"
    assert triaged.data["row_version"] == 2
    assert "Ollama" in (triaged.data["root_cause"] or "")

    # Ghi event client JS và Admin escalate thành phiếu
    ev_res = record_client_error(
        ops_env["op2"],
        OpsClientErrorDTO(message="Uncaught TypeError: Cannot read properties of null", page_path="/dashboard"),
    )
    assert ev_res.ok
    ev_id = int(ev_res.data["id"])
    esc = escalate_event_to_ticket(
        ops_env["admin"],
        OpsTicketEscalateDTO(event_id=ev_id, team_code="UI", priority="P2", assignee_user_id=2),
    )
    assert esc.ok, esc.message
    assert esc.data["source"] == "FROM_EVENT_LOG"
    assert esc.data["linked_event_id"] == ev_id

    with eng.connect() as conn:
        audits = conn.execute(select(recon_audit_log)).mappings().all()
        notifs = conn.execute(select(recon_notification)).mappings().all()
        att_rows = conn.execute(select(recon_support_attachment)).mappings().all()
        tkt_rows = conn.execute(select(recon_support_ticket)).mappings().all()
        evt_rows = conn.execute(select(recon_sys_event_log)).mappings().all()

    assert len(audits) >= 3
    assert len(notifs) >= 1
    assert len(att_rows) == 1
    assert len(tkt_rows) == 2
    assert len(evt_rows) >= 1
