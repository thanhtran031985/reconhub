"""Unit tests cho màn hình Kho dữ liệu (/datasets) và chọn nguồn Dataset trên /runs/new (Bước 4 Task 120)."""

from __future__ import annotations

import base64
import io
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import xlsxwriter
from sqlalchemy import create_engine, select

from app.core.config import get_settings
from app.core.context import Ctx, Role
from app.core.session import invalidate_user_session_cache
from app.db.metadata import metadata, recon_data_source, recon_run, recon_template, recon_template_version, recon_user
from app.engine.catalog import invalidate_catalog_cache
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache


def _walk_nodes(node: Any) -> list[Any]:
    out: list[Any] = []
    if node is None or isinstance(node, (str, int, float, bool)):
        return out
    if isinstance(node, (list, tuple)):
        for item in node:
            out.extend(_walk_nodes(item))
        return out
    out.append(node)
    children = getattr(node, "children", None)
    if children is not None:
        out.extend(_walk_nodes(children))
    for prop in ("leftSection", "rightSection", "label", "title", "actions"):
        pval = getattr(node, prop, None)
        if pval is not None and not isinstance(pval, (str, int, float, bool)):
            out.extend(_walk_nodes(pval))
    return out


def _find_by_id(root: Any, target_id: Any) -> Any | None:
    for n in _walk_nodes(root):
        if getattr(n, "id", None) == target_id:
            return n
    return None


def _encode_upload_b64(mime: str, raw: bytes) -> str:
    return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")


def _make_xlsx_bytes(rows: list[dict[str, Any]], headers: list[str]) -> bytes:
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    ws = wb.add_worksheet("Sheet1")
    for c_idx, h in enumerate(headers):
        ws.write(0, c_idx, h)
    for r_idx, row in enumerate(rows, start=1):
        for c_idx, h in enumerate(headers):
            val = row.get(h)
            ws.write(r_idx, c_idx, "" if val is None else val)
    wb.close()
    return buf.getvalue()


@pytest.fixture
def datasets_ui_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    invalidate_user_session_cache()
    invalidate_catalog_cache()
    clear_perm_cache()

    db_file = tmp_path / "datasets_ui_test.db"
    storage_dir = tmp_path / "storage"
    db_url = f"sqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "test-secret-key-datasets-ui-12345")
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)
    sync_from_code(engine)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    from tests.conftest import seed_perm_basics

    with engine.begin() as conn:
        u_admin = int(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="admin_ui",
                    FULL_NAME="Admin UI",
                    PASSWORD_HASH="hash",
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    CREATED_BY="sys",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            ).inserted_primary_key[0]  # type: ignore[index]
        )
        u_owner = int(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="owner_ui",
                    FULL_NAME="Owner UI",
                    PASSWORD_HASH="hash",
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    CREATED_BY="sys",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            ).inserted_primary_key[0]  # type: ignore[index]
        )
        u_op = int(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="operator_ui",
                    FULL_NAME="Operator UI",
                    PASSWORD_HASH="hash",
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    CREATED_BY="sys",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            ).inserted_primary_key[0]  # type: ignore[index]
        )
        u_viewer = int(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="viewer_ui",
                    FULL_NAME="Viewer UI",
                    PASSWORD_HASH="hash",
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    CREATED_BY="sys",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            ).inserted_primary_key[0]  # type: ignore[index]
        )
        seed_perm_basics(
            engine,
            {
                u_admin: ["ADMIN"],
                u_owner: ["TEMPLATE_OWNER"],
                u_op: ["OPERATOR"],
                u_viewer: ["VIEWER"],
            },
            conn=conn,
        )

    yield {
        "engine": engine,
        "admin": Ctx(user_id=u_admin, username="admin_ui", full_name="Admin UI", roles=[Role.ADMIN]),
        "owner": Ctx(user_id=u_owner, username="owner_ui", full_name="Owner UI", roles=[Role.TEMPLATE_OWNER]),
        "operator": Ctx(user_id=u_op, username="operator_ui", full_name="Operator UI", roles=[Role.OPERATOR]),
        "viewer": Ctx(user_id=u_viewer, username="viewer_ui", full_name="Viewer UI", roles=[Role.VIEWER]),
    }

    invalidate_catalog_cache()
    clear_perm_cache()
    engine.dispose()


def test_datasets_page_permission_gate_and_role_controls(
    datasets_ui_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm tra cổng phân quyền /datasets: chưa đăng nhập -> /login, VIEWER -> /forbidden, OWNER & OPERATOR render đúng quyền nút."""
    import app.ui.pages.datasets as ds_page

    # 1. Chưa đăng nhập -> chuyển hướng /login
    monkeypatch.setattr(ds_page, "get_current_ctx", lambda: None)
    anon_ui = ds_page.layout()
    loc_anon = _find_by_id(anon_ui, "ds-gate-redirect")
    assert loc_anon is not None
    assert loc_anon.href == "/login"

    # 2. VIEWER -> chuyển hướng /forbidden
    monkeypatch.setattr(ds_page, "get_current_ctx", lambda: datasets_ui_env["viewer"])
    viewer_ui = ds_page.layout()
    loc_viewer = _find_by_id(viewer_ui, "ds-gate-redirect")
    assert loc_viewer is not None
    assert loc_viewer.href == "/forbidden"

    # 3. TEMPLATE_OWNER -> mở đầy đủ nút Tạo Dataset, Thêm cột, Đồng bộ nguồn Report Studio
    monkeypatch.setattr(ds_page, "get_current_ctx", lambda: datasets_ui_env["owner"])
    owner_ui = ds_page.layout()
    assert _find_by_id(owner_ui, "ds-page-root") is not None
    create_btn_owner = _find_by_id(owner_ui, "ds-open-create-btn")
    sync_btn_owner = _find_by_id(owner_ui, "ds-sync-source-btn")
    add_col_btn_owner = _find_by_id(owner_ui, "ds-add-col-submit-btn")
    assert create_btn_owner is not None and not getattr(create_btn_owner, "disabled", False)
    assert sync_btn_owner is not None and not getattr(sync_btn_owner, "disabled", False)
    assert add_col_btn_owner is not None

    # 4. OPERATOR -> xem và upload được nhưng nút Tạo Dataset / Đồng bộ / Thêm cột bị vô hiệu hóa
    monkeypatch.setattr(ds_page, "get_current_ctx", lambda: datasets_ui_env["operator"])
    op_ui = ds_page.layout()
    assert _find_by_id(op_ui, "ds-page-root") is not None
    create_btn_op = _find_by_id(op_ui, "ds-open-create-btn")
    sync_btn_op = _find_by_id(op_ui, "ds-sync-source-btn")
    add_col_btn_op = _find_by_id(op_ui, "ds-add-col-submit-btn")
    assert create_btn_op is not None and create_btn_op.disabled is True
    assert sync_btn_op is not None and sync_btn_op.disabled is True
    assert add_col_btn_op is not None and add_col_btn_op.disabled is True


def test_datasets_four_states_render_helpers() -> None:
    """Kiểm tra đủ 4 trạng thái (đang tải, trống, lỗi giữ dữ liệu cũ + Thử lại, có dữ liệu) trên các hàm dựng UI."""
    from app.ui.pages.datasets import (
        render_dataset_columns_table,
        render_dataset_master_list,
        render_dataset_sample_table,
        render_ingest_batches_table,
    )

    # 1. Loading
    s_load = str(render_dataset_master_list(None, loading=True))
    assert "Skeleton" in s_load

    # 2. Empty
    s_empty = str(render_dataset_master_list([]))
    assert "Chưa có Dataset" in s_empty

    # 3. Error + Retry + giữ dữ liệu cũ nếu có
    old_items = [
        {
            "id": 1,
            "code": "SALES_OLD",
            "name": "Doanh thu cũ",
            "table_name": "RECON_DS_SALES_OLD",
            "default_write_mode": "APPEND",
            "row_count_cached": 12,
            "is_active": True,
        }
    ]
    err_ui = render_dataset_master_list(old_items, error="Mất kết nối tạm thời")
    s_err = str(err_ui)
    assert "Mất kết nối tạm thời" in s_err
    assert "Thử lại" in s_err
    assert "SALES_OLD" in s_err

    # 4. Data trên bảng cột, dữ liệu mẫu và lịch sử đợt nạp (kèm kiểm tra nút Hoàn tác theo vai trò & chế độ ghi)
    detail = {
        "id": 1,
        "code": "SALES",
        "name": "Doanh thu",
        "table_name": "RECON_DS_SALES",
        "columns": [
            {
                "col_name": "TXN_ID",
                "label": "Mã GD",
                "data_type": "STRING",
                "is_required": True,
                "is_business_key": True,
                "format_hint": None,
            }
        ],
    }
    assert "TXN_ID" in str(render_dataset_columns_table(detail))

    sample_ui = render_dataset_sample_table(
        {
            "columns": detail["columns"],
            "rows": [{"__ID": 1, "__BATCH_ID": 10, "__INGESTED_AT": "2026-12-05T10:00:00", "TXN_ID": "T001"}],
            "total_rows": 1,
        }
    )
    assert "T001" in str(sample_ui)

    batches = [
        {
            "id": 10,
            "source_type": "FILE_UPLOAD",
            "source_ref": "sales_a.csv",
            "write_mode": "APPEND",
            "status": "DONE",
            "total_rows": 2,
            "inserted_rows": 2,
            "updated_rows": 0,
            "deleted_rows": 0,
            "rejected_rows": 0,
            "created_by": "owner_ui",
            "created_at": "2026-12-05T10:00:00",
        },
        {
            "id": 11,
            "source_type": "FILE_UPLOAD",
            "source_ref": "sales_u.csv",
            "write_mode": "UPSERT",
            "status": "DONE",
            "total_rows": 2,
            "inserted_rows": 1,
            "updated_rows": 1,
            "deleted_rows": 0,
            "rejected_rows": 0,
            "created_by": "owner_ui",
            "created_at": "2026-12-05T10:05:00",
        },
    ]
    b_owner = render_ingest_batches_table(batches, can_rollback=True)
    rb_btn_10_owner = _find_by_id(b_owner, {"type": "ds-rollback-btn", "id": 10})
    rb_btn_11_owner = _find_by_id(b_owner, {"type": "ds-rollback-btn", "id": 11})
    assert rb_btn_10_owner is not None and not getattr(rb_btn_10_owner, "disabled", False)
    assert rb_btn_11_owner is None  # UPSERT không hiện nút hoàn tác theo batch

    b_op = render_ingest_batches_table(batches, can_rollback=False)
    rb_btn_10_op = _find_by_id(b_op, {"type": "ds-rollback-btn", "id": 10})
    assert rb_btn_10_op is not None and rb_btn_10_op.disabled is True


def test_datasets_workflow_create_add_col_preview_4_modes_sample_and_rollback(
    datasets_ui_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm thử luồng nghiệp vụ qua helper UI của /datasets: tạo Dataset -> thêm cột -> preview lỗi dòng -> 4 chế độ ghi -> xem mẫu -> hoàn tác APPEND."""
    import app.ui.pages.datasets as ds_page

    owner: Ctx = datasets_ui_env["owner"]
    operator: Ctx = datasets_ui_env["operator"]
    monkeypatch.setattr(ds_page, "get_current_ctx", lambda: owner)

    # 1. Tạo Dataset SALES_HUB (có BUSINESS_KEYS=['TXN_ID'] và PARTITION_COL='TXN_DATE')
    created_id, err, _ = ds_page.submit_create_dataset_form(
        owner,
        code="SALES_HUB",
        name="Kho doanh thu bán hàng",
        default_write_mode="UPSERT",
        partition_col="TXN_DATE",
        org_col=None,
        description="Dataset kiểm thử 4 chế độ",
        col_names=["TXN_ID", "TXN_DATE", "AMOUNT"],
        col_labels=["Mã giao dịch", "Ngày giao dịch", "Số tiền"],
        col_types=["STRING", "DATE", "NUMBER"],
        col_reqs=[True, True, True],
        col_bks=[True, False, False],
    )
    assert err is None
    assert created_id is not None and created_id > 0

    # 2. Thêm cột mới NOTE qua UI helper
    col_ok, col_err = ds_page.submit_add_column_form(
        owner,
        dataset_id=created_id,
        col_name="NOTE",
        label="Ghi chú",
        data_type="STRING",
        is_required=False,
    )
    assert col_ok is True and col_err is None

    # 3. Xem trước CSV có dòng lỗi (sai kiểu số) với tài khoản OPERATOR
    bad_csv = "TXN_ID,TXN_DATE,AMOUNT,NOTE\nT1,2026-02-01,1500.50,Hop le\nT2,2026-02-02,NOT_A_NUM,Loi so\n".encode("utf-8")
    prev_b64 = _encode_upload_b64("text/csv", bad_csv)
    prev_ui, prev_err = ds_page.run_preview_from_upload(operator, created_id, "bad.csv", prev_b64)
    assert prev_err is None
    s_prev = str(prev_ui)
    assert "T1" in s_prev
    assert "PARSE_NUMBER" in s_prev
    assert "NOT_A_NUM" in s_prev  # hiển thị bảng dòng lỗi rõ ràng
    direct_err_box = ds_page.render_ingest_preview_box(
        {
            "total_rows": 1,
            "valid_rows": 0,
            "rejected_rows": 1,
            "errors": [
                {
                    "row_no": 2,
                    "col_name": "AMOUNT",
                    "error_code": "INVALID_NUMBER",
                    "raw_value": "ABC",
                    "message": "Không hợp lệ",
                }
            ],
        }
    )
    assert "INVALID_NUMBER" in str(direct_err_box)

    # 4. Nạp đủ 4 chế độ: APPEND -> UPSERT -> REPLACE_RANGE -> TRUNCATE_LOAD
    # 4a. APPEND (2 dòng)
    csv_append = "TXN_ID,TXN_DATE,AMOUNT,NOTE\nT1,2026-02-01,1000,Dot 1\nT2,2026-02-05,2000,Dot 1\n".encode("utf-8")
    res_app, err_app = ds_page.run_ingest_from_upload(
        operator,
        created_id,
        "append1.csv",
        _encode_upload_b64("text/csv", csv_append),
        write_mode="APPEND",
    )
    assert err_app is None and res_app is not None
    assert res_app["row_count_cached"] == 2
    append_batch_id = int(res_app["batch"]["id"])

    # 4b. APPEND lô 2 (1 dòng T3) rồi Hoàn tác (Rollback) lô 2 -> về lại 2 dòng!
    csv_append_2 = "TXN_ID,TXN_DATE,AMOUNT,NOTE\nT3,2026-02-06,3000,Dot 2\n".encode("utf-8")
    res_app2, err_app2 = ds_page.run_ingest_from_upload(
        operator,
        created_id,
        "append2.csv",
        _encode_upload_b64("text/csv", csv_append_2),
        write_mode="APPEND",
    )
    assert err_app2 is None and res_app2 is not None
    assert res_app2["row_count_cached"] == 3
    batch2_id = int(res_app2["batch"]["id"])

    rb_ok, rb_msg = ds_page.execute_batch_rollback(owner, batch2_id, created_id)
    assert rb_ok is True
    assert "Đã hoàn tác" in rb_msg

    # 4c. UPSERT bằng file Excel (.xlsx): cập nhật T1 -> 1500, thêm mới T4 -> tổng 3 dòng
    xlsx_bytes = _make_xlsx_bytes(
        [
            {"TXN_ID": "T1", "TXN_DATE": "2026-02-01", "AMOUNT": 1500, "NOTE": "Cap nhat"},
            {"TXN_ID": "T4", "TXN_DATE": "2026-02-10", "AMOUNT": 4000, "NOTE": "Moi"},
        ],
        ["TXN_ID", "TXN_DATE", "AMOUNT", "NOTE"],
    )
    res_ups, err_ups = ds_page.run_ingest_from_upload(
        operator,
        created_id,
        "upsert.xlsx",
        _encode_upload_b64("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", xlsx_bytes),
        write_mode="UPSERT",
        dedup_policy="LAST_WINS",
    )
    assert err_ups is None and res_ups is not None
    assert res_ups["summary"]["updated_rows"] == 1
    assert res_ups["summary"]["inserted_rows"] == 1
    assert res_ups["row_count_cached"] == 3

    # 4d. REPLACE_RANGE cho ngày [2026-02-04 .. 2026-02-06]: xóa T2 (2026-02-05), giữ T1 & T4, chèn T5 -> tổng 3 dòng
    csv_rr = "TXN_ID,TXN_DATE,AMOUNT,NOTE\nT5,2026-02-05,2500,Thay ky\n".encode("utf-8")
    res_rr, err_rr = ds_page.run_ingest_from_upload(
        operator,
        created_id,
        "replace_range.csv",
        _encode_upload_b64("text/csv", csv_rr),
        write_mode="REPLACE_RANGE",
        range_from="2026-02-04",
        range_to="2026-02-06",
    )
    assert err_rr is None and res_rr is not None
    assert res_rr["summary"]["deleted_rows"] == 1
    assert res_rr["row_count_cached"] == 3

    # 4e. TRUNCATE_LOAD: làm mới toàn bộ bảng chỉ còn 1 dòng T9 -> tổng 1 dòng
    csv_trunc = "TXN_ID,TXN_DATE,AMOUNT,NOTE\nT9,2026-03-01,9900,Lam moi\n".encode("utf-8")
    res_tr, err_tr = ds_page.run_ingest_from_upload(
        operator,
        created_id,
        "truncate.csv",
        _encode_upload_b64("text/csv", csv_trunc),
        write_mode="TRUNCATE_LOAD",
    )
    assert err_tr is None and res_tr is not None
    assert res_tr["row_count_cached"] == 1

    # 5. Đọc dữ liệu mẫu xác nhận còn đúng T9
    sample_res = ds_page.load_sample_tab_ui(operator, created_id)
    assert "T9" in str(sample_res)
    assert "9900" in str(sample_res)
    _ = append_batch_id


def test_new_run_dataset_input_mode_selector_and_execution(
    datasets_ui_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm tra /runs/new cho phép chuyển sang chế độ 'Kho dữ liệu (Dataset)' và tạo Run với dataset_id."""
    import json

    import app.ui.pages.new_run as new_run_page
    from app.services.dataset import create_dataset, ingest_dataset_upload

    engine = datasets_ui_env["engine"]
    owner: Ctx = datasets_ui_env["owner"]
    operator: Ctx = datasets_ui_env["operator"]
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    # Tạo 1 Dataset active và nạp dữ liệu
    ds_res = create_dataset(
        owner,
        {
            "code": "DTP_FEED",
            "name": "Dữ liệu hóa đơn DTP từ kho",
            "default_write_mode": "APPEND",
            "columns": [
                {"col_name": "INVOICE_NO", "label": "Số hóa đơn", "data_type": "STRING", "is_required": True},
                {"col_name": "INV_DATETIME", "label": "Ngày lập hóa đơn", "data_type": "DATETIME", "is_required": True},
                {"col_name": "AMOUNT", "label": "Thành tiền", "data_type": "NUMBER", "is_required": True},
            ],
        },
    )
    assert ds_res.ok and ds_res.data is not None
    ds_id = int(ds_res.data["id"])
    csv_bytes = "INVOICE_NO,INV_DATETIME,AMOUNT\nINV01,2026-02-02 10:00:00,500000\n".encode("utf-8")
    ing_res = ingest_dataset_upload(operator, ds_id, "dtp.csv", csv_bytes)
    assert ing_res.ok

    # Seed Data Source + Active Template cho /runs/new
    cfg = json.loads(Path("samples/templates/DTP_HOA_DON_TAC_NGHIEP.json").read_text(encoding="utf-8"))
    with engine.begin() as conn:
        src_ds_id = int(
            conn.execute(
                recon_data_source.insert().values(
                    NAME="ORACLE_DEV_RUN",
                    ENV="DEV",
                    PURPOSE="SOURCE",
                    DB_TYPE="ORACLE",
                    HOST="localhost",
                    PORT=1521,
                    SERVICE_NAME="ORCL",
                    USERNAME="recon_ro",
                    IS_ACTIVE="Y",
                    IS_CURRENT_METADATA="N",
                    CREATED_BY="admin_ui",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            ).inserted_primary_key[0]
        )
        tmpl_id = int(
            conn.execute(
                recon_template.insert().values(
                    CODE="DTP_RUN_DS_TEST",
                    NAME="Template DTP Dataset",
                    OWNER="owner_ui",
                    STATUS="ACTIVE",
                    CURRENT_VERSION=1,
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            ).inserted_primary_key[0]
        )
        conn.execute(
            recon_template_version.insert().values(
                TEMPLATE_ID=tmpl_id,
                VERSION=1,
                STATUS="ACTIVE",
                CONFIG_JSON=cfg,
                DATA_SOURCE_ID=src_ds_id,
                DRY_RUN_OK="Y",
                CREATED_BY="owner_ui",
                CREATED_AT=now,
                ACTIVATED_AT=now,
            )
        )

    monkeypatch.setattr(new_run_page, "get_current_ctx", lambda: operator)
    opts = new_run_page.get_active_dataset_choices(operator)
    assert any(o["code"] == "DTP_FEED" for o in opts)

    # Render Card 1 ở chế độ DATASET -> hiển thị selector Dataset và metadata bảng RECON_DS_DTP_FEED
    card_ds = new_run_page.render_file_section(
        None,
        None,
        [],
        input_mode="DATASET",
        dataset_options=opts,
        selected_dataset_id=str(ds_id),
    )
    s_card = str(card_ds)
    assert "new-run-input-mode" in s_card
    assert "new-run-dataset-select" in s_card
    assert "RECON_DS_DTP_FEED" in s_card

    # Kiểm tra validate_inputs_and_enable_run mở khóa nút Chạy khi chọn Dataset (dù file_data=None)
    range_err, lock_reason, btn_disabled = new_run_page.validate_inputs_and_enable_run(
        "2026-02-01 00:00:00",
        "2026-02-05 23:59:59",
        None,
        {"id": tmpl_id, "version": 1, "config": cfg},
        "DATASET",
        opts[0],
    )
    assert range_err == ""
    assert lock_reason == ""
    assert btn_disabled is False

    # Thực thi handle_execute_run ở chế độ DATASET -> tạo bản ghi RECON_RUN với FILE_ID=None & dataset_table='RECON_DS_DTP_FEED'
    monkeypatch.setattr(
        "dash.callback_context",
        SimpleNamespace(triggered=[{"prop_id": "new-run-execute-btn.n_clicks", "value": 1}]),
    )
    modal_open, run_state, interval_disabled, _ = new_run_page.handle_execute_run(
        1,
        None,
        None,
        str(src_ds_id),
        {"id": tmpl_id, "version": 1, "config": cfg},
        None,
        "2026-02-01 00:00:00",
        "2026-02-05 23:59:59",
        ["BY_INVOICE"],
        "BDP",
        True,
        {"is_running": False},
        [],
        "DATASET",
        opts[0],
    )
    assert modal_open is False
    assert interval_disabled is False
    assert isinstance(run_state, dict) and run_state["is_running"] is True
    created_run_id = int(run_state["run_id"])

    with engine.connect() as conn:
        r_row = conn.execute(select(recon_run).where(recon_run.c.ID == created_run_id)).mappings().first()
        assert r_row is not None
        assert r_row["FILE_ID"] is None
        assert r_row["PARAMS_JSON"]["dataset_table"] == "RECON_DS_DTP_FEED"
        assert r_row["PARAMS_JSON"]["dataset_id"] == ds_id
