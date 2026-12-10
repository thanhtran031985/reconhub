"""Unit & integration tests cho Service OCR Auto-Ingest Hub & Approval Outbound Webhook (Task 130 Bước 3)."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, select

from app.core.config import get_settings
from app.core.context import Ctx
from app.core.time import utc_now_naive
from app.db.engine import dispose_db_engines
from app.db.metadata import (
    metadata,
    recon_audit_log,
    recon_webhook_outbox,
    recon_webhook_subscription,
)
from app.schemas.errors import ErrorCode
from app.schemas.ocr import (
    OcrDocReviewUpdateDTO,
    OcrIngestChannelCreateDTO,
    OcrIngestChannelUpdateDTO,
    OcrLineDTO,
    OcrProviderCreateDTO,
)
from app.services.menu_sync import sync_menus_safely
from app.services.ocr_ingest import (
    authenticate_http_ingest_channel,
    create_ocr_ingest_channel,
    delete_ocr_ingest_channel,
    list_ocr_ingest_channels,
    poll_due_watch_folders,
    rotate_ocr_channel_api_key,
    trigger_watch_folder_scan,
    update_ocr_ingest_channel,
)
from app.services.ocr_studio import (
    create_ocr_provider,
    create_ocr_upload_batch,
    delete_ocr_provider,
    get_ocr_doc_detail,
    list_ocr_docs,
    process_pending_ocr_docs,
    update_ocr_doc_review,
)
from app.services.perm import clear_perm_cache
from app.services.webhook_outbound import invalidate_webhook_subscription_cache

_SAMPLE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<HDon>
  <DLHDon>
    <TTChung>
      <SHDon>00009876</SHDon>
      <KHHDon>1C26TAA</KHHDon>
      <NLap>2026-12-09</NLap>
      <DVTTe>VND</DVTTe>
    </TTChung>
    <NDHDon>
      <NBan><Ten>Công ty TNHH Phát Triển ABC</Ten><MST>0312345678</MST></NBan>
      <NMua><Ten>Công ty ReconHub</Ten><MST>0309998888</MST></NMua>
      <DSHHDVu>
        <HHDVu>
          <STT>1</STT>
          <MHHDVu>SP01</MHHDVu>
          <THHDVu>Dịch vụ lưu kho tháng 12</THHDVu>
          <DVTinh>Tháng</DVTinh>
          <SLuong>2</SLuong>
          <DGia>5000000</DGia>
          <ThTien>10000000</ThTien>
          <TSuat>10%</TSuat>
        </HHDVu>
      </DSHHDVu>
      <TToan>
        <TgTCThue>10000000</TgTCThue>
        <TgTThue>1000000</TgTThue>
        <TgTTTBSo>11000000</TgTTTBSo>
      </TToan>
    </NDHDon>
  </DLHDon>
</HDon>
""".encode("utf-8")


@pytest.fixture()
def ingest_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db_path = tmp_path / "ocr_ingest_test.db"
    storage_dir = tmp_path / "storage"
    watch_root = tmp_path / "watch_root"
    storage_dir.mkdir()
    watch_root.mkdir()

    monkeypatch.setenv("RECON_DB_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("RECON_OCR_WATCH_ROOT", str(watch_root))
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://reconhub.internal")
    monkeypatch.setenv("RECON_SECRET_KEY", "a" * 32)
    get_settings.cache_clear()
    dispose_db_engines()
    clear_perm_cache()
    invalidate_webhook_subscription_cache()

    eng = create_engine(f"sqlite:///{db_path.as_posix()}")
    metadata.create_all(eng)
    sync_menus_safely(eng)

    admin_ctx = Ctx(user_id=99001, username="admin", full_name="Admin", roles=("ADMIN",), is_admin=True)
    op_ctx = Ctx(user_id=99002, username="operator", full_name="Operator", roles=("OPERATOR",), is_admin=False)
    yield {
        "engine": eng,
        "admin_ctx": admin_ctx,
        "op_ctx": op_ctx,
        "watch_root": watch_root,
        "storage_dir": storage_dir,
    }
    eng.dispose()
    dispose_db_engines()
    get_settings.cache_clear()
    clear_perm_cache()
    invalidate_webhook_subscription_cache()


def test_channel_crud_rbac_optimistic_lock_and_audit(ingest_env: dict[str, Any]) -> None:
    eng = ingest_env["engine"]
    admin_ctx = ingest_env["admin_ctx"]
    op_ctx = ingest_env["op_ctx"]

    # Operator không được tạo kênh
    res_forb = create_ocr_ingest_channel(
        op_ctx,
        OcrIngestChannelCreateDTO(code="CH_DENIED", name="Denied", channel_type="WATCH_FOLDER", watch_subpath="sub"),
        engine=eng,
    )
    assert not res_forb.ok
    assert res_forb.code == ErrorCode.FORBIDDEN

    # Admin tạo kênh HTTP_API -> trả plain_api_key duy nhất 1 lần
    res_api = create_ocr_ingest_channel(
        admin_ctx,
        OcrIngestChannelCreateDTO(code="API_ERP_IN", name="ERP đẩy chứng từ", channel_type="HTTP_API", dedup_mode="EXTERNAL_REF"),
        engine=eng,
    )
    assert res_api.ok, res_api.message
    assert res_api.data is not None
    ch_id = res_api.data["id"]
    first_key = res_api.data["plain_api_key"]
    assert first_key.startswith("ocrk_")
    assert res_api.data["has_api_key"] is True

    # List không bao giờ lộ plain_api_key
    res_list = list_ocr_ingest_channels(op_ctx, engine=eng)
    assert res_list.ok and res_list.data is not None
    assert len(res_list.data) == 1
    assert "plain_api_key" not in res_list.data[0]
    assert "api_key_enc" not in res_list.data[0]

    # Xác thực key đầu tiên thành công
    ch_auth, err, status = authenticate_http_ingest_channel("API_ERP_IN", first_key, engine=eng)
    assert ch_auth is not None and err is None and status == 200

    # Xoay khóa -> khóa cũ vô hiệu, khóa mới hợp lệ
    res_rot = rotate_ocr_channel_api_key(admin_ctx, ch_id, engine=eng)
    assert res_rot.ok and res_rot.data is not None
    second_key = res_rot.data["plain_api_key"]
    assert second_key != first_key
    assert authenticate_http_ingest_channel("API_ERP_IN", first_key, engine=eng)[2] == 401
    assert authenticate_http_ingest_channel("API_ERP_IN", second_key, engine=eng)[2] == 200

    # Optimistic locking STALE_DATA
    res_stale = update_ocr_ingest_channel(
        admin_ctx,
        ch_id,
        OcrIngestChannelUpdateDTO(name="Tên mới", row_version=1),
        engine=eng,
    )
    assert not res_stale.ok
    assert res_stale.code == ErrorCode.STALE_DATA

    # Update với đúng row_version hiện tại
    res_upd = update_ocr_ingest_channel(
        admin_ctx,
        ch_id,
        OcrIngestChannelUpdateDTO(name="ERP Đẩy Hóa Đơn", row_version=res_rot.data["row_version"]),
        engine=eng,
    )
    assert res_upd.ok and res_upd.data is not None
    assert res_upd.data["name"] == "ERP Đẩy Hóa Đơn"

    # Kiểm tra RECON_AUDIT_LOG không chứa plaintext API key
    with eng.connect() as conn:
        audits = conn.execute(
            select(recon_audit_log).where(recon_audit_log.c.ENTITY == "RECON_OCR_INGEST_CHANNEL")
        ).mappings().all()
    actions = {a["ACTION"] for a in audits}
    assert {"CREATE", "ROTATE_KEY", "UPDATE"}.issubset(actions)
    raw_dump = str(audits)
    assert first_key not in raw_dump
    assert second_key not in raw_dump


def test_watch_folder_e2e_worker_ocr_manual_approve_and_outbound_webhook(ingest_env: dict[str, Any]) -> None:
    eng = ingest_env["engine"]
    admin_ctx = ingest_env["admin_ctx"]
    watch_root: Path = ingest_env["watch_root"]

    # Đăng ký 1 Outbound Webhook lắng nghe OCR_DOC_APPROVED và OCR_DOC_READY
    now = utc_now_naive()
    with eng.begin() as conn:
        conn.execute(
            recon_webhook_subscription.insert().values(
                CODE="ERP_AP_HOOK",
                NAME="ERP Nhận Chứng Từ Đã Duyệt",
                TARGET_URL="https://erp.example.com/webhooks/ocr",
                EVENTS_JSON=["OCR_DOC_APPROVED", "OCR_DOC_READY"],
                SECRET_ENC="dummy_enc",
                TIMEOUT_SEC=10,
                MAX_RETRIES=3,
                ALLOW_PRIVATE_NET="N",
                IS_ACTIVE="Y",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_BY="admin",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )
    invalidate_webhook_subscription_cache()

    # Tạo kênh WATCH_FOLDER
    res_ch = create_ocr_ingest_channel(
        admin_ctx,
        OcrIngestChannelCreateDTO(
            code="WF_INVOICE_HCM",
            name="Thư mục hóa đơn HCM",
            channel_type="WATCH_FOLDER",
            doc_type_code="INVOICE",
            watch_subpath="hcm_invoices",
            poll_interval_sec=10,
            dedup_mode="SHA256",
        ),
        engine=eng,
    )
    assert res_ch.ok and res_ch.data is not None
    ch_id = res_ch.data["id"]

    # Thả file XML vào watch_root/hcm_invoices với mtime cũ hơn 10s
    inbox_dir = watch_root / "hcm_invoices"
    assert inbox_dir.exists()
    f1 = inbox_dir / "hd_9876.xml"
    f1.write_bytes(_SAMPLE_XML)
    old_ts = time.time() - 10.0
    os.utime(f1, (old_ts, old_ts))

    # Worker quét watch folder -> xếp hàng PENDING, chuyển file gốc sang processed/ (không xóa)
    queued = poll_due_watch_folders("w1", engine=eng, stability_sec=2.0)
    assert queued == 1
    assert not f1.exists()
    archived_files = list((inbox_dir / "processed").rglob("hd_9876.xml"))
    assert len(archived_files) == 1

    # Thả lại đúng nội dung đó -> chống trùng SHA-256, không tạo doc mới
    f_dup = inbox_dir / "hd_9876_copy.xml"
    f_dup.write_bytes(_SAMPLE_XML)
    os.utime(f_dup, (old_ts, old_ts))
    res_scan_dup = trigger_watch_folder_scan(admin_ctx, ch_id, process_immediately=False, stability_sec=0.0, engine=eng)
    assert res_scan_dup.ok and res_scan_dup.data is not None
    assert res_scan_dup.data["queued_count"] == 0
    assert res_scan_dup.data["duplicate_count"] == 1

    # Worker chạy OCR nền -> chuyển sang AUTO_OK (tuyệt đối KHÔNG tự APPROVED) + phát OCR_DOC_READY
    ocr_done = process_pending_ocr_docs("w1", engine=eng)
    assert ocr_done == 1

    res_docs = list_ocr_docs(admin_ctx, source_channel="WATCH_FOLDER", engine=eng)
    assert res_docs.ok and res_docs.data is not None
    assert len(res_docs.data) == 1
    doc = res_docs.data[0]
    assert doc["source_channel"] == "WATCH_FOLDER"
    assert doc["channel_code"] == "WF_INVOICE_HCM"
    assert doc["review_status"] == "AUTO_OK"  # 100% không tự duyệt

    with eng.connect() as conn:
        outbox_before = conn.execute(select(recon_webhook_outbox)).mappings().all()
    assert [r["EVENT_TYPE"] for r in outbox_before] == ["OCR_DOC_READY"]

    # Người dùng kiểm tra Side-by-Side và bấm Duyệt thủ công (APPROVED)
    detail = get_ocr_doc_detail(admin_ctx, doc["id"], engine=eng).data
    assert detail is not None
    dto_approve = OcrDocReviewUpdateDTO(
        doc_type_code=detail["doc_type_code"],
        header=detail["header"],
        lines=[
            OcrLineDTO(
                line_no=ln["line_no"],
                item_code=ln["item_code"],
                item_name=ln["item_name"],
                unit=ln["unit"],
                qty=ln["qty"],
                unit_price=ln["unit_price"],
                discount=ln["discount"],
                tax_rate=ln["tax_rate"],
                line_amount=ln["line_amount"],
            )
            for ln in detail["lines"]
        ],
        review_status="APPROVED",
        review_note="Kế toán đã kiểm tra và duyệt đẩy ERP",
        row_version=detail["row_version"],
    )
    res_app = update_ocr_doc_review(admin_ctx, doc["id"], dto_approve, engine=eng)
    assert res_app.ok and res_app.data is not None
    assert res_app.data["review_status"] == "APPROVED"
    assert res_app.data["webhook_enqueued_count"] == 1

    # Xác minh Outbox nhận đúng sự kiện OCR_DOC_APPROVED với đủ header, lines, download_url
    with eng.connect() as conn:
        approved_rows = conn.execute(
            select(recon_webhook_outbox).where(recon_webhook_outbox.c.EVENT_TYPE == "OCR_DOC_APPROVED")
        ).mappings().all()
    assert len(approved_rows) == 1
    env_payload = approved_rows[0]["PAYLOAD_JSON"]
    assert env_payload["event_type"] == "OCR_DOC_APPROVED"
    data = env_payload["data"]
    assert data["doc_id"] == doc["id"]
    assert data["source_channel"] == "WATCH_FOLDER"
    assert data["channel_code"] == "WF_INVOICE_HCM"
    assert data["approved_by"] == "admin"
    assert data["download_url"] == f"https://reconhub.internal/download/ocr-doc/{doc['id']}"
    assert data["header"]["doc_no"] == "00009876"
    assert len(data["lines"]) == 1
    assert data["lines"][0]["item_name"] == "Dịch vụ lưu kho tháng 12"

    # Xóa kênh đã có batch lịch sử phải thành công và giữ nguyên chứng từ lịch sử
    res_del = delete_ocr_ingest_channel(admin_ctx, ch_id, engine=eng)
    assert res_del.ok
    still_there = get_ocr_doc_detail(admin_ctx, doc["id"], engine=eng)
    assert still_there.ok


def test_delete_provider_referenced_by_channel_and_web_ui_bg_queue(ingest_env: dict[str, Any]) -> None:
    eng = ingest_env["engine"]
    admin_ctx = ingest_env["admin_ctx"]

    pv = create_ocr_provider(
        admin_ctx,
        OcrProviderCreateDTO(code="PV_REF_TEST", name="Offline Ref", provider_type="OFFLINE_RULE"),
        engine=eng,
    )
    assert pv.ok and pv.data is not None
    pv_id = pv.data["id"]

    ch = create_ocr_ingest_channel(
        admin_ctx,
        OcrIngestChannelCreateDTO(
            code="CH_WITH_PV",
            name="Kênh dùng provider",
            channel_type="WATCH_FOLDER",
            watch_subpath="pv_sub",
            provider_id=pv_id,
        ),
        engine=eng,
    )
    assert ch.ok

    # Xóa provider đang gắn vào kênh phải gỡ FK và thành công
    res_del_pv = delete_ocr_provider(admin_ctx, pv_id, engine=eng)
    assert res_del_pv.ok

    # Web UI upload ở chế độ chạy nền (process_immediately=False) -> PENDING + SOURCE_CHANNEL=WEB_UI
    res_bg = create_ocr_upload_batch(
        admin_ctx,
        files=[("ui_bg_invoice.xml", _SAMPLE_XML)],
        doc_type_code="AUTO",
        process_immediately=False,
        engine=eng,
    )
    assert res_bg.ok and res_bg.data is not None
    assert res_bg.data["docs"][0]["review_status"] == "PENDING"
    assert res_bg.data["docs"][0]["source_channel"] == "WEB_UI"

    # Bộ lọc theo source_channel=WEB_UI
    only_ui = list_ocr_docs(admin_ctx, source_channel="WEB_UI", engine=eng)
    assert only_ui.ok and only_ui.data is not None
    assert len(only_ui.data) == 1
    only_api = list_ocr_docs(admin_ctx, source_channel="HTTP_API", engine=eng)
    assert only_api.ok and only_api.data == []


def test_excel_invoice_header_extraction_both_two_col_and_colon_formats_and_queue_monitor(
    ingest_env: dict[str, Any],
    tmp_path: Path,
) -> None:
    """Xác minh file Excel trích xuất đủ Invoice Header (cả dạng 2 cột A|B lẫn Nhãn: Giá trị) + Queue Monitor + lọc ngày."""
    import xlsxwriter

    from app.services.ocr_studio import get_ocr_queue_monitor

    eng = ingest_env["engine"]
    admin_ctx = ingest_env["admin_ctx"]

    # Tạo file Excel đặt Nhãn ở cột A và Giá trị ở cột B (KHÔNG có dấu ':') — tình huống thực tế phổ biến nhất
    xlsx_path = tmp_path / "hd_two_col.xlsx"
    wb = xlsxwriter.Workbook(str(xlsx_path))
    ws = wb.add_worksheet("HoaDon")
    ws.write(0, 0, "HÓA ĐƠN GIÁ TRỊ GIA TĂNG")
    meta = [
        ("Ký hiệu hóa đơn", "1C26TXX"),
        ("Số hóa đơn", "00088123"),
        ("Ngày hóa đơn", "2026-12-10"),
        ("Đơn vị bán hàng", "Công ty TNHH Dịch Vụ Miền Đông"),
        ("MST người bán", "3603456789"),
        ("Đơn vị mua hàng", "Công ty Cổ phần ReconHub"),
        ("MST người mua", "0309998888"),
        ("Loại tiền", "VND"),
    ]
    for idx, (k, v) in enumerate(meta, start=2):
        ws.write(idx, 0, k)
        ws.write(idx, 1, v)
    headers = ["STT", "Mã hàng", "Tên hàng hóa", "ĐVT", "Số lượng", "Đơn giá", "Thuế suất", "Thành tiền"]
    for c, h in enumerate(headers):
        ws.write(11, c, h)
    ws.write_row(12, 0, [1, "BX01", "Dịch vụ bốc xếp container", "Cont", 2, 2000000, 10, 4000000])
    ws.write_row(13, 0, [2, "LB02", "Phí lưu bãi pallet", "Pallet", 10, 100000, 10, 1000000])
    ws.write(15, 0, "Cộng tiền hàng")
    ws.write(15, 1, 5000000)
    ws.write(16, 0, "Tiền thuế GTGT")
    ws.write(16, 1, 500000)
    ws.write(17, 0, "Tổng cộng tiền thanh toán")
    ws.write(17, 1, 5500000)
    wb.close()

    res_up = create_ocr_upload_batch(
        admin_ctx,
        files=[(xlsx_path.name, xlsx_path.read_bytes())],
        doc_type_code="AUTO",
        process_immediately=True,
        engine=eng,
    )
    assert res_up.ok and res_up.data is not None
    doc = res_up.data["docs"][0]
    assert doc["review_status"] == "AUTO_OK", doc.get("validation")
    hdr = doc["header"]
    assert hdr["doc_no"] == "00088123"
    assert hdr["doc_series"] == "1C26TXX"
    assert hdr["doc_date"] == "2026-12-10"
    assert hdr["seller_tax_code"] == "3603456789"
    assert str(hdr["total_amount"]) == "5500000"
    assert len(doc["lines"]) == 2

    # Queue monitor báo đúng số lượng AUTO_OK và has_active_work=False
    mon = get_ocr_queue_monitor(admin_ctx, engine=eng)
    assert mon.ok and mon.data is not None
    assert mon.data["auto_ok"] >= 1
    assert mon.data["has_active_work"] is False

    # Lọc theo ngày quá khứ -> rỗng; lọc theo khoảng rộng chứa hôm nay -> có bản ghi
    past = list_ocr_docs(admin_ctx, date_from="2020-01-01", date_to="2020-01-02", engine=eng)
    assert past.ok and past.data == []
    wide = list_ocr_docs(admin_ctx, date_from="2020-01-01", date_to="2030-12-31", engine=eng)
    assert wide.ok and wide.data is not None and len(wide.data) >= 1

