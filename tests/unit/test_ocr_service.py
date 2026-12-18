"""Unit test cho tầng Service & Repo OCR Document Studio (Task 128)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import create_engine, select

from app.core.config import get_settings
from app.core.context import Ctx
from app.db.engine import dispose_db_engines
from app.db.metadata import metadata, recon_audit_log
from app.schemas.dataset import DatasetColSpec, DatasetCreateDTO
from app.schemas.errors import ErrorCode
from app.schemas.ocr import (
    OcrDocReviewUpdateDTO,
    OcrDocTypeCreateDTO,
    OcrDocTypeUpdateDTO,
    OcrFieldSpec,
    OcrLineDTO,
    OcrPartnerHintDTO,
    OcrProviderCreateDTO,
    OcrProviderUpdateDTO,
)
from app.services.dataset import create_dataset
from app.services.menu_sync import sync_menus_safely
from app.services.ocr_studio import (
    create_ocr_doc_type,
    create_ocr_partner_hint,
    create_ocr_provider,
    create_ocr_upload_batch,
    delete_ocr_doc_type,
    delete_ocr_partner_hint,
    delete_ocr_provider,
    export_ocr_doc_excel,
    get_ocr_doc_detail,
    inspect_ollama_runtime,
    list_ocr_doc_types,
    list_ocr_docs,
    list_ocr_partner_hints,
    list_ocr_providers,
    ping_ocr_provider,
    preview_ocr_prompt,
    process_pending_ocr_docs,
    purge_ocr_doc_file,
    push_ocr_doc_to_dataset,
    reprocess_ocr_doc,
    unload_ollama_model,
    update_ocr_doc_review,
    update_ocr_doc_type,
    update_ocr_provider,
)
from app.services.perm import clear_perm_cache

SAMPLE_TT78_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<HDon>
  <DLHDon>
    <TTChung>
      <KHHDon>1C26TAA</KHHDon>
      <SHDon>00001234</SHDon>
      <NLap>2026-12-09</NLap>
      <DVTTe>VND</DVTTe>
    </TTChung>
    <NDHDon>
      <NBan>
        <Ten>Cong ty TNHH Thiet bi ABC</Ten>
        <MST>0100109106</MST>
      </NBan>
      <NMua>
        <Ten>Cong ty Co phan XYZ</Ten>
        <MST>0301234567</MST>
      </NMua>
      <DSHHDVu>
        <HHDVu>
          <STT>1</STT>
          <MHHDVu>00123</MHHDVu>
          <THHDVu>Giay in A4 Double A</THHDVu>
          <DVTinh>Ram</DVTinh>
          <SLuong>10</SLuong>
          <DGia>75000</DGia>
          <ThTien>750000</ThTien>
          <TSuat>10%</TSuat>
        </HHDVu>
      </DSHHDVu>
      <TToan>
        <TgTCThue>750000</TgTCThue>
        <TgTThue>75000</TgTThue>
        <TgTTTBSo>825000</TgTTTBSo>
      </TToan>
    </NDHDon>
  </DLHDon>
</HDon>
"""


@pytest.fixture()
def ocr_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Ctx, Ctx]:
    db_file = tmp_path / "ocr_test.db"
    db_url = f"sqlite:///{db_file}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    dispose_db_engines()
    get_settings.cache_clear()
    clear_perm_cache()
    engine = create_engine(db_url)
    metadata.create_all(engine)
    sync_menus_safely(engine)
    admin_ctx = Ctx(user_id=99001, username="admin", full_name="Admin", roles=("ADMIN",), is_admin=True)
    op_ctx = Ctx(user_id=99002, username="operator", full_name="Operator", roles=("OPERATOR",), is_admin=False)
    try:
        yield engine, admin_ctx, op_ctx
    finally:
        engine.dispose()
        dispose_db_engines()
        get_settings.cache_clear()
        clear_perm_cache()


def test_doc_type_crud_and_system_lock(ocr_env: tuple[Any, Ctx, Ctx]) -> None:
    engine, admin_ctx, op_ctx = ocr_env
    res_list = list_ocr_doc_types(admin_ctx, engine=engine)
    assert res_list.ok and isinstance(res_list.data, list)
    codes = {d["code"] for d in res_list.data}
    assert {"INVOICE", "PO", "SO", "DO"}.issubset(codes)

    # Không cho OPERATOR tạo loại chứng từ
    res_forb = create_ocr_doc_type(op_ctx, OcrDocTypeCreateDTO(code="CONTRACT", name="Hợp đồng"), engine=engine)
    assert not res_forb.ok and res_forb.code == ErrorCode.FORBIDDEN

    # ADMIN tạo loại chứng từ tùy chỉnh
    res_create = create_ocr_doc_type(
        admin_ctx,
        OcrDocTypeCreateDTO(
            code="CONTRACT",
            name="Hợp đồng kinh tế",
            header_schema=[OcrFieldSpec(name="doc_no", label="Số hợp đồng", required=True)],
        ),
        engine=engine,
    )
    assert res_create.ok and res_create.data is not None
    dt_id = int(res_create.data["id"])

    # Cập nhật thành công và kiểm tra STALE_DATA
    res_upd = update_ocr_doc_type(
        admin_ctx,
        dt_id,
        OcrDocTypeUpdateDTO(name="Hợp đồng mua bán", row_version=1),
        engine=engine,
    )
    assert res_upd.ok and res_upd.data["row_version"] == 2
    res_stale = update_ocr_doc_type(
        admin_ctx,
        dt_id,
        OcrDocTypeUpdateDTO(name="Stale", row_version=1),
        engine=engine,
    )
    assert not res_stale.ok and res_stale.code == ErrorCode.STALE_DATA

    # Không cho xóa loại chứng từ hệ thống INVOICE
    inv_id = next(d["id"] for d in res_list.data if d["code"] == "INVOICE")
    res_lock = delete_ocr_doc_type(admin_ctx, inv_id, engine=engine)
    assert not res_lock.ok and res_lock.code == ErrorCode.OCR_DOC_TYPE_SYSTEM_LOCKED

    # Xóa được loại custom
    res_del = delete_ocr_doc_type(admin_ctx, dt_id, engine=engine)
    assert res_del.ok


def test_provider_crud_fernet_no_secret_leak_and_ollama_ping(ocr_env: tuple[Any, Ctx, Ctx]) -> None:
    engine, admin_ctx, op_ctx = ocr_env
    res_forb = create_ocr_provider(
        op_ctx,
        OcrProviderCreateDTO(code="OPENAI_TEST", name="OpenAI", provider_type="OPENAI_COMPATIBLE"),
        engine=engine,
    )
    assert not res_forb.ok and res_forb.code == ErrorCode.FORBIDDEN

    res_create = create_ocr_provider(
        admin_ctx,
        OcrProviderCreateDTO(
            code="OPENAI_MAIN",
            name="OpenAI GPT-4o Mini",
            provider_type="OPENAI_COMPATIBLE",
            base_url="https://api.openai.com/v1",
            model_name="gpt-4o-mini",
            api_key="sk-super-secret-value-999",
            headers={"X-Tenant": "reconhub"},
            is_default=True,
        ),
        engine=engine,
    )
    assert res_create.ok and res_create.data is not None
    # Không lộ secret ra response
    assert res_create.data["has_api_key"] is True
    assert res_create.data["has_headers"] is True
    assert "api_key" not in res_create.data
    assert "sk-super-secret-value-999" not in str(res_create.data)

    # Ping OpenAI qua MockTransport
    pid = int(res_create.data["id"])
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"data": [{"id": "gpt-4o-mini"}]}))
    res_ping = ping_ocr_provider(admin_ctx, pid, transport=transport, engine=engine)
    assert res_ping.ok and res_ping.data["ok"] is True

    # Tạo Ollama Local provider -> ping thật qua MockTransport + test khi Ollama tắt
    res_ol = create_ocr_provider(
        admin_ctx,
        OcrProviderCreateDTO(
            code="OLLAMA_LOCAL",
            name="Ollama Local Qwen 2.5",
            provider_type="OLLAMA_LOCAL",
            base_url="http://127.0.0.1:11434",
            model_name="qwen2.5:7b",
            allow_private_net=True,
        ),
        engine=engine,
    )
    assert res_ol.ok and res_ol.data is not None

    def _ollama_ok_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.6.5"})
        if req.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen2.5:7b", "size": 4_600_000_000}]})
        return httpx.Response(200, json={})

    res_ol_ping = ping_ocr_provider(
        admin_ctx,
        int(res_ol.data["id"]),
        transport=httpx.MockTransport(_ollama_ok_handler),
        engine=engine,
    )
    assert res_ol_ping.ok and res_ol_ping.data is not None and res_ol_ping.data["ok"] is True

    def _ollama_down_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused")

    res_ol_down = ping_ocr_provider(
        admin_ctx,
        int(res_ol.data["id"]),
        transport=httpx.MockTransport(_ollama_down_handler),
        engine=engine,
    )
    assert res_ol_down.ok and res_ol_down.data is not None and res_ol_down.data["ok"] is False
    assert "11434" in str(res_ol_down.data["message"])

    # Update & Delete
    res_upd = update_ocr_provider(admin_ctx, pid, OcrProviderUpdateDTO(name="OpenAI Updated", row_version=1), engine=engine)
    assert res_upd.ok and res_upd.data["name"] == "OpenAI Updated"
    assert len(list_ocr_providers(admin_ctx, engine=engine).data) == 2
    assert delete_ocr_provider(admin_ctx, pid, engine=engine).ok


def test_partner_hint_and_prompt_preview(ocr_env: tuple[Any, Ctx, Ctx]) -> None:
    engine, admin_ctx, _ = ocr_env
    list_ocr_doc_types(admin_ctx, engine=engine)
    res_hint = create_ocr_partner_hint(
        admin_ctx,
        OcrPartnerHintDTO(
            doc_type_code="INVOICE",
            partner_key="0100109106",
            partner_name="Công ty ABC",
            hint_text="Luôn lấy SHDon làm số hóa đơn 8 chữ số.",
        ),
        engine=engine,
    )
    assert res_hint.ok and res_hint.data is not None
    assert len(list_ocr_partner_hints(admin_ctx, doc_type_code="INVOICE", engine=engine).data) == 1

    res_prev = preview_ocr_prompt(
        admin_ctx,
        doc_type_code="INVOICE",
        exec_mode="TEXT_ONLY",
        sample_text="HÓA ĐƠN GTGT\nSố: 00001234",
        engine=engine,
    )
    assert res_prev.ok and res_prev.data is not None
    assert "0100109106" in res_prev.data["system_prompt"]
    assert res_prev.data["ollama_request_options"]["model"] == "qwen2.5:7b"
    assert delete_ocr_partner_hint(admin_ctx, int(res_hint.data["id"]), engine=engine).ok


def test_full_upload_review_export_dataset_and_purge_flow(ocr_env: tuple[Any, Ctx, Ctx]) -> None:
    engine, admin_ctx, _ = ocr_env

    # 1. Upload & quét XML TT78
    res_up = create_ocr_upload_batch(
        admin_ctx,
        files=[("hoa_don_001.xml", SAMPLE_TT78_XML)],
        doc_type_code="AUTO",
        process_immediately=True,
        engine=engine,
    )
    assert res_up.ok and res_up.data is not None
    doc = res_up.data["docs"][0]
    doc_id = int(doc["id"])
    assert doc["doc_type_code"] == "INVOICE"
    assert doc["review_status"] == "AUTO_OK"
    assert doc["header"]["doc_no"] == "00001234"
    assert len(doc["lines"]) == 1
    assert doc["lines"][0]["item_code"] == "00123"

    # 2. List & Detail
    assert len(list_ocr_docs(admin_ctx, search="hoa_don", engine=engine).data) == 1
    detail = get_ocr_doc_detail(admin_ctx, doc_id, engine=engine).data
    assert detail["row_version"] == 2  # create=1 -> extraction=2

    # 3. Review update + STALE_DATA
    res_stale = update_ocr_doc_review(
        admin_ctx,
        doc_id,
        OcrDocReviewUpdateDTO(header=detail["header"], lines=[], row_version=99),
        engine=engine,
    )
    assert not res_stale.ok and res_stale.code == ErrorCode.STALE_DATA

    updated_header = dict(detail["header"])
    updated_header["po_no"] = "PO-2026-088"
    res_rev = update_ocr_doc_review(
        admin_ctx,
        doc_id,
        OcrDocReviewUpdateDTO(
            header=updated_header,
            lines=[
                OcrLineDTO(
                    line_no=1,
                    item_code="00123",
                    item_name="Giay in A4 Double A",
                    unit="Ram",
                    qty=Decimal("10"),
                    unit_price=Decimal("75000"),
                    line_amount=Decimal("750000"),
                )
            ],
            review_status="APPROVED",
            review_note="Đã đối chiếu bản gốc",
            row_version=detail["row_version"],
        ),
        engine=engine,
    )
    assert res_rev.ok and res_rev.data["review_status"] == "APPROVED"

    # 4. Export Excel 2 sheet
    res_exp = export_ocr_doc_excel(admin_ctx, doc_id, engine=engine)
    assert res_exp.ok and Path(res_exp.data["export_path"]).exists()

    # 5. Đẩy sang Dataset nội bộ
    ds_res = create_dataset(
        admin_ctx,
        DatasetCreateDTO(
            code="OCR_INV_TEST",
            name="Dataset Hóa đơn OCR",
            columns=[
                DatasetColSpec(col_name="DOC_NO", data_type="STRING", nullable=False),
                DatasetColSpec(col_name="ITEM_CODE", data_type="STRING", nullable=True),
                DatasetColSpec(col_name="ITEM_NAME", data_type="STRING", nullable=True),
                DatasetColSpec(col_name="QTY", data_type="NUMBER", nullable=True),
                DatasetColSpec(col_name="LINE_AMOUNT", data_type="NUMBER", nullable=True),
            ],
        ),
    )
    assert ds_res.ok and ds_res.data is not None
    ds_id = int(ds_res.data["id"])
    res_push = push_ocr_doc_to_dataset(admin_ctx, doc_id, ds_id, engine=engine)
    assert res_push.ok and res_push.data["pushed_rows"] == 1

    # 6. Xóa file tạm chủ động -> ghi PURGED_AT + RECON_AUDIT_LOG + chặn reprocess
    phys_path = Path(detail["storage_path"])
    assert phys_path.exists()
    res_purge = purge_ocr_doc_file(admin_ctx, doc_id, engine=engine)
    assert res_purge.ok and res_purge.data["removed_physical"] is True
    assert not phys_path.exists()

    res_reproc = reprocess_ocr_doc(admin_ctx, doc_id, engine=engine)
    assert not res_reproc.ok and res_reproc.code == ErrorCode.OCR_FILE_PURGED

    with engine.connect() as conn:
        audit_actions = [
            r[0]
            for r in conn.execute(
                select(recon_audit_log.c.ACTION).where(recon_audit_log.c.ENTITY == "RECON_OCR_DOC")
            ).fetchall()
        ]
    assert "APPROVED" in audit_actions
    assert "PUSH_DATASET" in audit_actions
    assert "PURGE_TEMP" in audit_actions


def test_worker_processes_pending_ocr_docs(ocr_env: tuple[Any, Ctx, Ctx]) -> None:
    engine, admin_ctx, _ = ocr_env
    res_up = create_ocr_upload_batch(
        admin_ctx,
        files=[("queued_inv.xml", SAMPLE_TT78_XML)],
        doc_type_code="AUTO",
        process_immediately=False,
        engine=engine,
    )
    assert res_up.ok and res_up.data["docs"][0]["review_status"] == "PENDING"
    processed = process_pending_ocr_docs("worker-test", engine=engine, limit=5)
    assert processed == 1
    doc = get_ocr_doc_detail(admin_ctx, int(res_up.data["docs"][0]["id"]), engine=engine).data
    assert doc["review_status"] == "AUTO_OK"


def test_ollama_runtime_inspect_unload_and_two_tier_extraction(ocr_env: tuple[Any, Ctx, Ctx]) -> None:
    import json

    import cv2
    import numpy as np

    engine, admin_ctx, op_ctx = ocr_env

    # Tạo Provider Ollama Local
    res_pv = create_ocr_provider(
        admin_ctx,
        OcrProviderCreateDTO(
            code="OLLAMA_TWO_TIER",
            name="Ollama Local 2 Tầng",
            provider_type="OLLAMA_LOCAL",
            base_url="http://127.0.0.1:11434",
            model_name="qwen2.5:7b",
            exec_mode="TEXT_ONLY",
            timeout_sec=420,
            allow_private_net=True,
            extra_config={
                "local_privacy_mode": True,
                "enable_vision_fallback": True,
                "auto_lightweight_fallback": True,
                "keep_alive": "10m",
            },
        ),
        engine=engine,
    )
    assert res_pv.ok and res_pv.data is not None
    pv_id = int(res_pv.data["id"])

    calls: list[tuple[str, dict[str, Any] | None]] = []

    def _handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8")) if req.content else None
        calls.append((req.url.path, body))
        if req.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.6.5"})
        if req.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"name": "qwen2.5:7b", "size": 4_600_000_000, "details": {"parameter_size": "7.6B", "quantization_level": "Q4_K_M"}},
                        {"name": "qwen2.5vl:7b", "size": 5_900_000_000, "details": {"parameter_size": "8.3B", "quantization_level": "Q4_K_M"}},
                    ]
                },
            )
        if req.url.path == "/api/ps":
            return httpx.Response(
                200,
                json={"models": [{"name": "qwen2.5:7b", "size": 5_000_000_000, "size_vram": 0, "expires_at": "2026-12-09T11:00:00Z"}]},
            )
        if req.url.path == "/api/generate":
            return httpx.Response(200, json={"done": True})
        if req.url.path == "/api/chat":
            model = str((body or {}).get("model") or "")
            msgs = (body or {}).get("messages") or []
            has_images = any(isinstance(m, dict) and bool(m.get("images")) for m in msgs)
            if has_images or "vl" in model:
                # Vòng Vision Fallback trả về kết quả đúng toán học
                payload = {
                    "doc_type_code": "INVOICE",
                    "header": {
                        "doc_no": "00008899",
                        "doc_date": "2026-12-09",
                        "seller_name": "CONG TY ABC",
                        "seller_tax_code": "0100109106",
                        "subtotal_amount": "1000000",
                        "tax_amount": "100000",
                        "total_amount": "1100000",
                    },
                    "lines": [
                        {
                            "line_no": 1,
                            "item_code": "SP01",
                            "item_name": "Phan mem ke toan",
                            "unit": "Goi",
                            "qty": "2",
                            "unit_price": "500000",
                            "discount": "0",
                            "tax_rate": "10",
                            "line_amount": "1000000",
                        }
                    ],
                }
            else:
                # Vòng text trả về lệch thành tiền để kích hoạt Self-Correction rồi Vision Fallback
                payload = {
                    "doc_type_code": "INVOICE",
                    "header": {
                        "doc_no": "00008899",
                        "doc_date": "2026-12-09",
                        "subtotal_amount": "1000000",
                        "tax_amount": "100000",
                        "total_amount": "9999999",
                    },
                    "lines": [
                        {
                            "line_no": 1,
                            "item_name": "Phan mem ke toan",
                            "qty": "2",
                            "unit_price": "500000",
                            "line_amount": "1000000",
                        }
                    ],
                }
            return httpx.Response(
                200,
                json={
                    "model": model,
                    "message": {"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)},
                    "done": True,
                    "total_duration": 1_500_000_000,
                    "prompt_eval_count": 300,
                    "eval_count": 90,
                },
            )
        return httpx.Response(404, json={"error": "not found"})

    transport = httpx.MockTransport(_handler)

    # 1. RBAC: Operator không được inspect/unload Ollama runtime
    assert not inspect_ollama_runtime(op_ctx, provider_id=pv_id, transport=transport, engine=engine).ok
    assert not unload_ollama_model(op_ctx, model_name="qwen2.5:7b", provider_id=pv_id, transport=transport, engine=engine).ok

    # 2. Admin inspect & unload thành công + ghi RECON_AUDIT_LOG
    insp = inspect_ollama_runtime(admin_ctx, provider_id=pv_id, transport=transport, engine=engine)
    assert insp.ok and insp.data is not None
    assert insp.data["version"] == "0.6.5"
    assert len(insp.data["installed_models"]) == 2
    assert len(insp.data["running_models"]) == 1

    unloaded = unload_ollama_model(admin_ctx, model_name="qwen2.5:7b", provider_id=pv_id, transport=transport, engine=engine)
    assert unloaded.ok and unloaded.data is not None
    assert "qwen2.5:7b" in unloaded.data["unloaded_models"]
    with engine.connect() as conn:
        pv_audits = [
            r[0]
            for r in conn.execute(
                select(recon_audit_log.c.ACTION).where(recon_audit_log.c.ENTITY == "RECON_OCR_PROVIDER")
            ).fetchall()
        ]
    assert "OLLAMA_UNLOAD" in pv_audits

    # 3. Upload ảnh PNG & chạy với Ollama Local -> text lệch -> tự chuyển Vision Fallback -> AUTO_OK + lưu ollama_metrics
    img = np.full((120, 360, 3), 255, dtype=np.uint8)
    cv2.putText(img, "HOA DON GTGT 00008899", (12, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 0), 2)
    ok_enc, buf = cv2.imencode(".png", img)
    assert ok_enc
    res_up = create_ocr_upload_batch(
        admin_ctx,
        files=[("scan_ollama.png", buf.tobytes())],
        doc_type_code="INVOICE",
        provider_id=pv_id,
        process_immediately=True,
        transport=transport,
        engine=engine,
    )
    assert res_up.ok and res_up.data is not None
    doc_id = int(res_up.data["docs"][0]["id"])
    detail = get_ocr_doc_detail(admin_ctx, doc_id, engine=engine).data
    assert detail is not None
    assert detail["review_status"] == "AUTO_OK"
    assert detail["header"]["doc_no"] == "00008899"
    metrics = (detail.get("raw_ocr") or {}).get("ollama_metrics") or {}
    assert metrics.get("used_vision_fallback") is True
    assert metrics.get("model_used") == "qwen2.5vl:7b"
    assert int(metrics.get("duration_ms") or 0) > 0
    trace = (detail.get("raw_ocr") or {}).get("processing_trace") or {}
    assert int(trace.get("total_duration_ms") or 0) >= 1
    step_codes = [s["code"] for s in trace.get("steps") or []]
    assert "DETECT_FORMAT" in step_codes
    assert "VISION_OCR" in step_codes
    assert "OLLAMA_TEXT" in step_codes
    assert "OLLAMA_VISION_FALLBACK" in step_codes
    assert "VALIDATE_DECIMAL" in step_codes

    # 4. Xóa Provider đã từng dùng trong batch vẫn thành công và giữ nguyên chứng từ lịch sử
    res_del_pv = delete_ocr_provider(admin_ctx, pv_id, engine=engine)
    assert res_del_pv.ok
    detail_after = get_ocr_doc_detail(admin_ctx, doc_id, engine=engine).data
    assert detail_after is not None and detail_after["review_status"] == "AUTO_OK"


def test_ocr_provider_fallback_models_on_429_and_cooldown(ocr_env: tuple[Any, Ctx, Ctx], tmp_path: Path) -> None:
    """Khi model chính và fallback 1 dính HTTP 429, OCR Studio tự nhảy sang fallback 2 và nhớ cooldown."""
    import json
    from unittest.mock import patch

    import docx
    import httpx

    from app.engine.ocr_llm import clear_model_cooldowns

    clear_model_cooldowns()
    engine, admin_ctx, _op_ctx = ocr_env
    # Đảm bảo đã seed default doc types
    assert list_ocr_doc_types(admin_ctx, engine=engine).ok

    pv_res = create_ocr_provider(
        admin_ctx,
        OcrProviderCreateDTO(
            code="GEMINI_OCR_FB",
            name="Gemini Multi Model",
            provider_type="GEMINI",
            base_url="https://generativelanguage.googleapis.com/v1beta",
            model_name="gemini-2.5-flash",
            fallback_models=["gemini-2.5-flash-lite", "gemini-2.0-flash", "gemini-2.5-flash"],
            api_key="test-key",
        ),
        engine=engine,
    )
    assert pv_res.ok and isinstance(pv_res.data, dict)
    assert pv_res.data["fallback_models"] == ["gemini-2.5-flash-lite", "gemini-2.0-flash"]
    pv_id = int(pv_res.data["id"])

    upd = update_ocr_provider(
        admin_ctx,
        pv_id,
        OcrProviderUpdateDTO(
            fallback_models=["gemini-2.5-flash-lite", "gemini-2.0-flash"],
            row_version=int(pv_res.data["row_version"]),
        ),
        engine=engine,
    )
    assert upd.ok and isinstance(upd.data, dict)
    assert upd.data["fallback_models"] == ["gemini-2.5-flash-lite", "gemini-2.0-flash"]

    called_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        called_urls.append(url)
        if "gemini-2.5-flash:" in url or "gemini-2.5-flash-lite:" in url:
            return httpx.Response(429, json={"error": {"message": "RESOURCE_EXHAUSTED"}})
        payload = {
            "doc_type_code": "INVOICE",
            "header": {"doc_no": "FB-0099", "total_amount": "150000"},
            "lines": [{"line_no": 1, "item_name": "Dich vu", "line_amount": "150000"}],
            "confidence_score": "0.95",
        }
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": json.dumps(payload, ensure_ascii=False)}]}}]},
        )

    transport = httpx.MockTransport(handler)
    docx_path = tmp_path / "sample.docx"
    d = docx.Document()
    d.add_paragraph("HOA DON GTGT\nSo hoa don: FB-0099\nTong tien: 150000")
    d.save(str(docx_path))
    docx_bytes = docx_path.read_bytes()

    with patch("app.engine.ocr_llm.validate_url", return_value="https://generativelanguage.googleapis.com"):
        res_batch_1 = create_ocr_upload_batch(
            admin_ctx,
            files=[("inv1.docx", docx_bytes)],
            doc_type_code="INVOICE",
            provider_id=pv_id,
            process_immediately=True,
            transport=transport,
            engine=engine,
        )
        assert res_batch_1.ok and isinstance(res_batch_1.data, dict)
        doc1_id = int(res_batch_1.data["docs"][0]["id"])
        det1 = get_ocr_doc_detail(admin_ctx, doc1_id, engine=engine).data
        assert det1 is not None
        assert det1["header"]["doc_no"] == "FB-0099"
        trace1 = (det1.get("raw_ocr") or {}).get("processing_trace") or {}
        step_codes1 = [s["code"] for s in trace1.get("steps") or []]
        assert "LLM_MODEL_FALLBACK" in step_codes1
        assert any("gemini-2.0-flash" in str(s.get("label") or "") for s in trace1.get("steps") or [])

        calls_before = len(called_urls)
        res_batch_2 = create_ocr_upload_batch(
            admin_ctx,
            files=[("inv2.docx", docx_bytes)],
            doc_type_code="INVOICE",
            provider_id=pv_id,
            process_immediately=True,
            transport=transport,
            engine=engine,
        )
        assert res_batch_2.ok
        new_calls = called_urls[calls_before:]
        assert new_calls and all("gemini-2.0-flash:generateContent" in u for u in new_calls)
    clear_model_cooldowns()

