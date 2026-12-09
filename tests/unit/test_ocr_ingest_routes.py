"""Unit & Flask route tests cho Web API /api/v1/ocr/ingest/<channel_code> (Task 130 Bước 3)."""

from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import Any

import pytest
from flask import Flask
from sqlalchemy import create_engine

from app.core.config import get_settings
from app.core.context import Ctx
from app.db.engine import dispose_db_engines
from app.db.metadata import metadata
from app.routes.ocr_ingest_routes import ocr_ingest_bp
from app.schemas.ocr import OcrIngestChannelCreateDTO, OcrIngestChannelUpdateDTO
from app.services.menu_sync import sync_menus_safely
from app.services.ocr_ingest import create_ocr_ingest_channel, update_ocr_ingest_channel
from app.services.ocr_studio import process_pending_ocr_docs
from app.services.perm import clear_perm_cache

_SAMPLE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<HDon>
  <DLHDon>
    <TTChung>
      <SHDon>00005555</SHDon>
      <KHHDon>1C26TBB</KHHDon>
      <NLap>2026-12-09</NLap>
      <DVTTe>VND</DVTTe>
    </TTChung>
    <NDHDon>
      <NBan><Ten>Nhà cung cấp API Test</Ten><MST>0311112222</MST></NBan>
      <NMua><Ten>ReconHub</Ten><MST>0309998888</MST></NMua>
      <DSHHDVu>
        <HHDVu>
          <STT>1</STT>
          <MHHDVu>M01</MHHDVu>
          <THHDVu>Cước vận tải đường bộ</THHDVu>
          <DVTinh>Chuyến</DVTinh>
          <SLuong>1</SLuong>
          <DGia>2000000</DGia>
          <ThTien>2000000</ThTien>
          <TSuat>10%</TSuat>
        </HHDVu>
      </DSHHDVu>
      <TToan>
        <TgTCThue>2000000</TgTCThue>
        <TgTThue>200000</TgTThue>
        <TgTTTBSo>2200000</TgTTTBSo>
      </TToan>
    </NDHDon>
  </DLHDon>
</HDon>
""".encode("utf-8")


@pytest.fixture()
def api_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db_path = tmp_path / "ocr_api_test.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir()

    monkeypatch.setenv("RECON_DB_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("RECON_SECRET_KEY", "b" * 32)
    get_settings.cache_clear()
    dispose_db_engines()
    clear_perm_cache()

    eng = create_engine(f"sqlite:///{db_path.as_posix()}")
    metadata.create_all(eng)
    sync_menus_safely(eng)

    admin_ctx = Ctx(user_id=99001, username="admin", full_name="Admin", roles=("ADMIN",), is_admin=True)

    ch_a = create_ocr_ingest_channel(
        admin_ctx,
        OcrIngestChannelCreateDTO(
            code="ERP_A",
            name="Kênh ERP A",
            channel_type="HTTP_API",
            doc_type_code="INVOICE",
            max_file_mb=1,
            dedup_mode="SHA256",
        ),
        engine=eng,
    ).data
    assert ch_a is not None

    ch_b = create_ocr_ingest_channel(
        admin_ctx,
        OcrIngestChannelCreateDTO(
            code="ERP_B",
            name="Kênh ERP B",
            channel_type="HTTP_API",
            doc_type_code="AUTO",
            max_file_mb=2,
            dedup_mode="EXTERNAL_REF",
        ),
        engine=eng,
    ).data
    assert ch_b is not None

    app = Flask(__name__)
    app.register_blueprint(ocr_ingest_bp)

    yield {
        "engine": eng,
        "client": app.test_client(),
        "admin_ctx": admin_ctx,
        "ch_a": ch_a,
        "ch_b": ch_b,
    }
    eng.dispose()
    dispose_db_engines()
    get_settings.cache_clear()


def test_http_api_multipart_ingest_worker_and_get_status(api_env: dict[str, Any]) -> None:
    client = api_env["client"]
    eng = api_env["engine"]
    key_a = api_env["ch_a"]["plain_api_key"]

    # 1. Thiếu / sai API key -> 401
    r_unauth = client.post("/api/v1/ocr/ingest/ERP_A", json={"filename": "a.xml", "content_base64": "eA=="})
    assert r_unauth.status_code == 401
    assert r_unauth.headers.get("Cache-Control") == "no-store"

    # 2. Multipart với Bearer Token -> 202 Accepted
    r_ok = client.post(
        "/api/v1/ocr/ingest/ERP_A",
        headers={"Authorization": f"Bearer {key_a}"},
        data={
            "files": (io.BytesIO(_SAMPLE_XML), "hd_api_5555.xml"),
            "external_ref_id": "ERP-REF-5555",
        },
        content_type="multipart/form-data",
    )
    assert r_ok.status_code == 202, r_ok.get_json()
    assert r_ok.headers.get("Cache-Control") == "no-store"
    body = r_ok.get_json()
    assert body["ok"] is True
    assert body["status"] == "QUEUED"
    assert len(body["doc_ids"]) == 1
    doc_id = body["doc_ids"][0]

    # 3. Gửi trùng nội dung SHA-256 -> 409 Conflict kèm existing_doc_id
    r_dup = client.post(
        "/api/v1/ocr/ingest/ERP_A",
        headers={"X-API-Key": key_a},
        data={"files": (io.BytesIO(_SAMPLE_XML), "hd_api_5555_again.xml")},
        content_type="multipart/form-data",
    )
    assert r_dup.status_code == 409
    assert r_dup.get_json()["duplicates"][0]["existing_doc_id"] == doc_id

    # 4. Worker chạy OCR nền -> GET tra cứu trả AUTO_OK + Header + Lines
    assert process_pending_ocr_docs("w-api", engine=eng) == 1
    r_get = client.get(f"/api/v1/ocr/ingest/ERP_A/docs/{doc_id}", headers={"X-API-Key": key_a})
    assert r_get.status_code == 200
    assert r_get.headers.get("Cache-Control") == "no-store"
    doc_data = r_get.get_json()["data"]
    assert doc_data["review_status"] == "AUTO_OK"
    assert doc_data["header"]["doc_no"] == "00005555"
    assert len(doc_data["lines"]) == 1

    # 5. Chống IDOR: kênh ERP_B không được xem doc thuộc ERP_A
    key_b = api_env["ch_b"]["plain_api_key"]
    r_idor = client.get(f"/api/v1/ocr/ingest/ERP_B/docs/{doc_id}", headers={"X-API-Key": key_b})
    assert r_idor.status_code == 404


def test_http_api_json_base64_dedup_ext_ref_size_limit_and_inactive(api_env: dict[str, Any]) -> None:
    client = api_env["client"]
    eng = api_env["engine"]
    admin_ctx = api_env["admin_ctx"]
    ch_a = api_env["ch_a"]
    key_a = ch_a["plain_api_key"]
    key_b = api_env["ch_b"]["plain_api_key"]

    # JSON base64 trên kênh ERP_B (DEDUP_MODE=EXTERNAL_REF)
    b64 = base64.b64encode(_SAMPLE_XML).decode("ascii")
    r_json = client.post(
        "/api/v1/ocr/ingest/ERP_B",
        headers={"X-API-Key": key_b},
        json={
            "filename": "inv_b.xml",
            "content_base64": b64,
            "external_ref_id": "EXT-REF-UNIQUE-01",
        },
    )
    assert r_json.status_code == 202
    first_id = r_json.get_json()["doc_ids"][0]

    # Gửi lại cùng external_ref_id -> 409
    r_ref_dup = client.post(
        "/api/v1/ocr/ingest/ERP_B",
        headers={"X-API-Key": key_b},
        json={
            "filename": "inv_b_v2.xml",
            "content_base64": b64,
            "external_ref_id": "EXT-REF-UNIQUE-01",
        },
    )
    assert r_ref_dup.status_code == 409
    assert r_ref_dup.get_json()["duplicates"][0]["existing_doc_id"] == first_id

    # Đuôi tệp không hợp lệ -> 400
    r_bad_ext = client.post(
        "/api/v1/ocr/ingest/ERP_B",
        headers={"X-API-Key": key_b},
        json={"filename": "malware.exe", "content_base64": base64.b64encode(b"MZ").decode("ascii")},
    )
    assert r_bad_ext.status_code == 400

    # Loại chứng từ override không tồn tại -> 400
    r_bad_dt = client.post(
        "/api/v1/ocr/ingest/ERP_B",
        headers={"X-API-Key": key_b},
        json={
            "filename": "inv_bad_dt.xml",
            "content_base64": b64,
            "doc_type_code": "KHONG_TON_TAI",
        },
    )
    assert r_bad_dt.status_code == 400

    # Quá dung lượng (> 1 MB trên kênh ERP_A) -> 413
    oversized = b"X" * (1024 * 1024 + 2048)
    r_big = client.post(
        "/api/v1/ocr/ingest/ERP_A",
        headers={"X-API-Key": key_a},
        data={"files": (io.BytesIO(oversized), "too_big.xml")},
        content_type="multipart/form-data",
    )
    assert r_big.status_code == 413

    # Tắt kênh ERP_A -> 403 Forbidden
    update_ocr_ingest_channel(admin_ctx, ch_a["id"], OcrIngestChannelUpdateDTO(is_active=False), engine=eng)
    r_inactive = client.post(
        "/api/v1/ocr/ingest/ERP_A",
        headers={"X-API-Key": key_a},
        json={"filename": "inv.xml", "content_base64": b64},
    )
    assert r_inactive.status_code == 403
