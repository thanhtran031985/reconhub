"""Unit tests cho Inbound Data API UI builders, JS & CSS tokens (Task 1016 — Bước 2)."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

import pytest

from app.ui.components.inbound_api_builders import (
    AUTH_TYPE_LABELS,
    INBOUND_STATUS_META,
    WRITE_ACTION_LABELS,
    build_inbound_curl_snippets,
    inbound_status_badge,
    render_dry_run_result_panel,
    render_inbound_pipeline_card,
    render_log_detail_panel,
    render_sample_field_tree,
    render_targets_list,
    render_validation_rules_list,
)

ROOT = Path(__file__).resolve().parents[2]
BUILDERS_PY = ROOT / "app" / "ui" / "components" / "inbound_api_builders.py"
CUSTOM_CSS = ROOT / "app" / "ui" / "assets" / "custom.css"


def _flatten_text(node: Any) -> str:
    if node is None:
        return ""
    if isinstance(node, (str, int, float, bool)):
        return str(node)
    if isinstance(node, (list, tuple)):
        return " ".join(_flatten_text(x) for x in node)
    children = getattr(node, "children", None)
    return _flatten_text(children)


def _walk_components(node: Any) -> list[Any]:
    out: list[Any] = []
    if node is None or isinstance(node, (str, int, float, bool)):
        return out
    if isinstance(node, (list, tuple)):
        for item in node:
            out.extend(_walk_components(item))
        return out
    out.append(node)
    children = getattr(node, "children", None)
    if children is not None:
        out.extend(_walk_components(children))
    return out


def _collect_ids(node: Any) -> list[Any]:
    ids: list[Any] = []
    for comp in _walk_components(node):
        cid = getattr(comp, "id", None)
        if cid is not None:
            ids.append(cid)
    return ids


# ---------------------------------------------------------------------------
# 1. Status badge & label maps
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", list(INBOUND_STATUS_META.keys()))
def test_inbound_status_badge_all_known_statuses(status: str) -> None:
    expected_label, expected_tone, expected_icon = INBOUND_STATUS_META[status]
    badge = inbound_status_badge(status)
    assert badge.children == expected_label
    assert badge.color == expected_tone
    assert badge.leftSection.icon == expected_icon


def test_inbound_status_badge_unknown_and_empty() -> None:
    empty_badge = inbound_status_badge(None)
    assert empty_badge.children == "Không rõ"
    assert empty_badge.color == "off"

    unknown_badge = inbound_status_badge("CUSTOM_STATE")
    assert unknown_badge.children == "CUSTOM_STATE"
    assert unknown_badge.color == "off"


def test_label_maps_complete() -> None:
    assert set(AUTH_TYPE_LABELS.keys()) == {
        "HMAC_SHA256",
        "BEARER_TOKEN",
        "API_KEY",
        "OAUTH2_CLIENT_CREDENTIALS",
    }
    assert set(WRITE_ACTION_LABELS.keys()) == {
        "INSERT",
        "UPDATE",
        "UPSERT",
        "DELETE",
        "ACTION_DRIVEN",
        "REPLACE_BY_PARENT_KEY",
    }


# ---------------------------------------------------------------------------
# 2. Pipeline card
# ---------------------------------------------------------------------------


def test_render_inbound_pipeline_card_empty() -> None:
    comp = render_inbound_pipeline_card(None)
    assert comp.className == "ia-wf-empty"
    assert "Chọn một Inbound API" in _flatten_text(comp)


def test_render_inbound_pipeline_card_sync_hmac() -> None:
    api_detail = {
        "code": "O2C_SO_INGEST",
        "name": "Tiếp nhận Đơn hàng O2C",
        "is_active": True,
        "execution_mode": "SYNC",
        "allowed_methods": ["POST", "PUT"],
        "auth_type": "HMAC_SHA256",
        "delete_policy": "SOFT_DELETE",
        "validation_rules": {
            "fields": [{"field": "order_no", "required": True}],
            "conditional": [],
            "cross_field": [{"name": "sum_chk", "left": "total", "op": "eq", "right": "sum(lines.amt)"}],
            "referential": [],
        },
        "targets": [
            {
                "step_order": 1,
                "target_name": "Header đơn hàng",
                "table_name": "RECON_DS_O2C_SO_HDR",
                "write_action_default": "UPSERT",
            }
        ],
    }
    comp = render_inbound_pipeline_card(api_detail)
    txt = _flatten_text(comp)
    assert "O2C_SO_INGEST" in txt
    assert "Bên thứ 3 gửi vào" in txt
    assert "Xác thực & Chống trùng" in txt
    assert "Kiểm tra Payload động" in txt
    assert "Ghi Cha–Con nguyên tử" in txt
    assert "2 luật" in txt
    assert "RECON_DS_O2C_SO_HDR" in txt
    assert "Idempotency-Key" in txt


def test_render_inbound_pipeline_card_async_oauth2_parent_child() -> None:
    api_detail = {
        "code": "O2C_INVOICE_SYNC",
        "name": "Đồng bộ Hóa đơn O2C",
        "is_active": False,
        "execution_mode": "ASYNC",
        "allowed_methods": ["POST", "PUT", "DELETE"],
        "auth_type": "OAUTH2_CLIENT_CREDENTIALS",
        "oauth_client_id": "erp-o2c-client",
        "delete_policy": "HARD_DELETE",
        "validation_rules": {"fields": [], "conditional": [], "cross_field": [], "referential": []},
        "targets": [
            {
                "step_order": 2,
                "target_name": "Chi tiết hóa đơn",
                "table_name": "RECON_DS_O2C_INV_LINE",
                "write_action_default": "REPLACE_BY_PARENT_KEY",
            },
            {
                "step_order": 1,
                "target_name": "Hóa đơn gốc",
                "table_name": "RECON_DS_O2C_INV_HDR",
                "write_action_default": "ACTION_DRIVEN",
            },
        ],
    }
    comp = render_inbound_pipeline_card(api_detail)
    txt = _flatten_text(comp)
    assert "erp-o2c-client" in txt
    assert "Bất đồng bộ (ASYNC)" in txt
    assert "RECON_DS_O2C_INV_HDR" in txt
    assert "RECON_DS_O2C_INV_LINE" in txt
    assert "2 bảng đích" in txt
    assert "Xóa cứng (HARD_DELETE)" in txt
    assert txt.index("RECON_DS_O2C_INV_HDR") < txt.index("RECON_DS_O2C_INV_LINE")


# ---------------------------------------------------------------------------
# 3. Validation rules list
# ---------------------------------------------------------------------------


def test_render_validation_rules_list_empty() -> None:
    comp = render_validation_rules_list(None)
    assert "Chưa có luật kiểm tra" in _flatten_text(comp)
    assert _collect_ids(comp) == []

    comp2 = render_validation_rules_list({"fields": [], "conditional": [], "cross_field": [], "referential": []})
    assert "Chưa có luật kiểm tra" in _flatten_text(comp2)


def test_render_validation_rules_list_all_four_groups_and_disabled() -> None:
    rules = {
        "fields": [
            {
                "field": "currency",
                "records_path": "$",
                "required": True,
                "data_type": "STRING",
                "lookup": {"lookup_type": "O2C_CURRENCY"},
            },
            {
                "field": "qty",
                "records_path": "$.lines[*]",
                "min_value": "1",
                "max_value": "9999",
            },
        ],
        "conditional": [
            {
                "name": "Bắt buộc lý do hủy",
                "when": {"and": [{"field": "status", "op": "eq", "value": "CANCELLED"}]},
                "then_required": ["cancel_reason"],
            }
        ],
        "cross_field": [
            {
                "name": "Khớp tổng đơn hàng",
                "left": "total_amount",
                "op": "eq",
                "right": "sum(lines.qty * lines.unit_price)",
                "tolerance": "0.01",
            }
        ],
        "referential": [
            {
                "field": "order_no",
                "dataset_code": "O2C_SO_HDR",
                "key_col": "ORDER_NO",
                "exclude_deleted": True,
            }
        ],
    }

    enabled_comp = render_validation_rules_list(rules, disabled=False)
    txt = _flatten_text(enabled_comp)
    assert "Luật theo trường & Danh mục (Field / Lookup)" in txt
    assert "Luật điều kiện (When / Then)" in txt
    assert "Luật chéo & Tổng dòng con (Cross-field / Sum)" in txt
    assert "Kiểm tra khóa cha (Referential exists_in)" in txt
    assert "O2C_CURRENCY" in txt
    assert "cancel_reason" in txt
    assert "sum(lines.qty * lines.unit_price)" in txt
    assert "RECON_DS_O2C_SO_HDR.ORDER_NO" in txt

    del_btns = [
        c
        for c in _walk_components(enabled_comp)
        if isinstance(getattr(c, "id", None), dict) and c.id.get("type") == "ia-rule-del-btn"
    ]
    assert len(del_btns) == 5
    assert all(btn.disabled is False for btn in del_btns)
    assert {(b.id["group"], b.id["idx"]) for b in del_btns} == {
        ("fields", 0),
        ("fields", 1),
        ("conditional", 0),
        ("cross_field", 0),
        ("referential", 0),
    }

    disabled_comp = render_validation_rules_list(rules, disabled=True)
    del_btns_dis = [
        c
        for c in _walk_components(disabled_comp)
        if isinstance(getattr(c, "id", None), dict) and c.id.get("type") == "ia-rule-del-btn"
    ]
    assert len(del_btns_dis) == 5
    assert all(btn.disabled is True for btn in del_btns_dis)


# ---------------------------------------------------------------------------
# 4. Targets list (Parent -> Child)
# ---------------------------------------------------------------------------


def test_render_targets_list_empty_and_parent_child() -> None:
    empty_comp = render_targets_list([], dataset_map={})
    assert "Chưa cấu hình bảng đích" in _flatten_text(empty_comp)

    dataset_map = {
        10: {"id": 10, "code": "O2C_SO_HDR", "table_name": "RECON_DS_O2C_SO_HDR"},
        11: {"id": 11, "code": "O2C_SO_LINE", "table_name": "RECON_DS_O2C_SO_LINE"},
    }
    targets = [
        {
            "step_order": 2,
            "target_name": "Dòng chi tiết đơn hàng",
            "target_dataset_id": 11,
            "records_path": "$.lines[*]",
            "write_action_default": "REPLACE_BY_PARENT_KEY",
            "parent_key_cols": ["ORDER_NO"],
            "parent_key_inherit": {"ORDER_NO": "$.order_no"},
            "field_mapping": {
                "LINE_NO": "line_no",
                "SKU": {"source": "sku", "default": "N/A"},
            },
        },
        {
            "step_order": 1,
            "target_name": "Đơn hàng cha",
            "target_dataset_id": 10,
            "records_path": "$",
            "write_action_default": "UPSERT",
            "business_key_cols": ["ORDER_NO"],
            "field_mapping": {"ORDER_NO": "order_no"},
        },
    ]

    comp = render_targets_list(targets, dataset_map=dataset_map, disabled=False)
    txt = _flatten_text(comp)
    assert "RECON_DS_O2C_SO_HDR" in txt
    assert "RECON_DS_O2C_SO_LINE" in txt
    assert "Thay thế theo khóa cha" in txt
    assert "ORDER_NO ← $.order_no" in txt
    assert "SKU ← sku (mặc định: N/A)" in txt
    assert txt.index("Bước 1") < txt.index("Bước 2")

    ids = _collect_ids(comp)
    edit_ids = [i for i in ids if isinstance(i, dict) and i.get("type") == "ia-tgt-edit-btn"]
    del_ids = [i for i in ids if isinstance(i, dict) and i.get("type") == "ia-tgt-del-btn"]
    assert len(edit_ids) == 2
    assert len(del_ids) == 2
    # Original index preserved even after step_order sorting
    assert edit_ids[0]["idx"] == 1
    assert edit_ids[1]["idx"] == 0

    comp_dis = render_targets_list(targets, dataset_map=dataset_map, disabled=True)
    del_btns = [
        c
        for c in _walk_components(comp_dis)
        if isinstance(getattr(c, "id", None), dict) and c.id.get("type") == "ia-tgt-del-btn"
    ]
    assert len(del_btns) == 2
    assert all(b.disabled is True for b in del_btns)


# ---------------------------------------------------------------------------
# 5. Sample field tree
# ---------------------------------------------------------------------------


def test_render_sample_field_tree_empty_and_o2c() -> None:
    empty = render_sample_field_tree(None)
    assert "Phân tích cây trường" in _flatten_text(empty)

    sample_tree = {
        "root_fields": [
            {"path": "order_no", "type": "STRING"},
            {"path": "customer_code", "type": "STRING"},
            "total_amount",
        ],
        "array_targets": [
            {
                "records_path": "$.lines[*]",
                "fields": [{"path": "line_no", "type": "INTEGER"}, "sku", "qty", "unit_price"],
            }
        ],
    }
    comp = render_sample_field_tree(sample_tree)
    txt = _flatten_text(comp)
    assert "Trường gốc ($)" in txt
    assert "order_no (STRING)" in txt
    assert "total_amount" in txt
    assert "$.lines[*]" in txt
    assert "line_no (INTEGER)" in txt
    assert "unit_price" in txt


def test_render_sample_field_tree_with_real_extract_sample_field_tree() -> None:
    from app.engine.json_extract import extract_sample_field_tree

    raw_json = (
        '{"order_no": "SO-100", "retry_count": 3, "is_vip": true, '
        '"lines": [{"line_no": 1, "sku": "ITEM-01", "qty": 5}]}'
    )
    tree = extract_sample_field_tree(raw_json)
    comp = render_sample_field_tree(tree)
    txt = _flatten_text(comp)
    assert "order_no (string)" in txt
    assert "retry_count (integer)" in txt
    assert "is_vip (boolean)" in txt
    assert "$.lines[*]" in txt
    assert "line_no (integer)" in txt
    assert "sku (string)" in txt
    assert "qty (integer)" in txt


def test_build_inbound_curl_snippets_url_encodes_oauth_multi_scope() -> None:
    out = build_inbound_curl_snippets(
        {
            "code": "O2C_MULTI_SCOPE",
            "auth_type": "OAUTH2_CLIENT_CREDENTIALS",
            "oauth_client_id": "erp-multi-svc",
            "oauth_scope": "orders:write payments:write",
        },
        base_url="http://127.0.0.1:8060",
    )
    assert "scope=orders%3Awrite+payments%3Awrite" in out["oauth_token_curl"]
    assert "scope=orders:write payments:write" not in out["oauth_token_curl"]


# ---------------------------------------------------------------------------
# 6. cURL snippets (4 Auth modes + zero secret leak)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("auth_type", "expected_in_ingest", "expect_oauth_step"),
    [
        ("HMAC_SHA256", "X-ReconHub-Signature: sha256=<HMAC_HEX>", False),
        ("BEARER_TOKEN", "Authorization: Bearer <YOUR_TOKEN>", False),
        ("API_KEY", "X-Custom-Key: <YOUR_KEY>", False),
        ("OAUTH2_CLIENT_CREDENTIALS", "Authorization: Bearer <ACCESS_TOKEN>", True),
    ],
)
def test_build_inbound_curl_snippets_all_auth_modes(
    auth_type: str,
    expected_in_ingest: str,
    expect_oauth_step: bool,
) -> None:
    secret_marker = "DO_NOT_LEAK_REAL_VALUE"
    api_detail = {
        "code": "O2C_BILLING",
        "auth_type": auth_type,
        "allowed_methods": ["POST", "PUT"],
        "signature_header": "X-ReconHub-Signature",
        "timestamp_header": "X-ReconHub-Timestamp",
        "api_key_header": "X-Custom-Key",
        "oauth_client_id": "erp-billing-svc",
        "oauth_scope": "ingest:write",
        "plain_secret": secret_marker,
        "secret_enc": secret_marker,
    }
    out = build_inbound_curl_snippets(
        api_detail,
        base_url="http://127.0.0.1:8060/",
        sample_payload={"invoice_no": "INV-001"},
    )
    assert set(out.keys()) == {
        "endpoint_url",
        "token_url",
        "oauth_token_curl",
        "ingest_curl",
        "combined_curl",
    }
    assert out["endpoint_url"] == "http://127.0.0.1:8060/api/v1/ingest/O2C_BILLING"
    assert out["token_url"] == "http://127.0.0.1:8060/api/v1/ingest/oauth/token"
    assert expected_in_ingest in out["ingest_curl"]
    assert "Idempotency-Key" in out["ingest_curl"]
    assert "INV-001" in out["ingest_curl"]

    if expect_oauth_step:
        assert "/api/v1/ingest/oauth/token" in out["oauth_token_curl"]
        assert "grant_type=client_credentials" in out["oauth_token_curl"]
        assert "client_id=erp-billing-svc" in out["oauth_token_curl"]
        assert "client_secret=<YOUR_CLIENT_SECRET>" in out["oauth_token_curl"]
        assert "scope=ingest%3Awrite" in out["oauth_token_curl"]
        assert out["oauth_token_curl"] in out["combined_curl"]
        assert out["ingest_curl"] in out["combined_curl"]
    else:
        assert out["oauth_token_curl"] == ""
        assert out["combined_curl"] == out["ingest_curl"]

    # Zero leaked secrets anywhere in generated snippets
    for val in out.values():
        assert secret_marker not in val


# ---------------------------------------------------------------------------
# 7. Dry-run & Live FastAPI result panel
# ---------------------------------------------------------------------------


def test_render_dry_run_result_panel_none_valid_422_and_live() -> None:
    empty = render_dry_run_result_panel(None)
    assert "Chạy thử Dry-Run" in _flatten_text(empty)

    valid_res = {
        "valid": True,
        "validation_errors": [],
        "total_received": 5,
        "total_would_insert": 4,
        "total_would_update": 1,
        "total_would_delete": 0,
        "total_would_skip_stale": 0,
        "targets": [
            {
                "step_order": 1,
                "target_name": "Đơn hàng",
                "table_name": "RECON_DS_O2C_SO_HDR",
                "write_action": "UPSERT",
                "rows_received": 5,
                "would_insert": 4,
                "would_update": 1,
                "would_delete": 0,
                "would_skip_stale": 0,
                "sample_rows": [{"id": i} for i in range(5)],
            }
        ],
    }
    comp_ok = render_dry_run_result_panel(valid_res)
    txt_ok = _flatten_text(comp_ok)
    assert "200 Hợp lệ" in txt_ok
    assert "RECON_DS_O2C_SO_HDR" in txt_ok
    assert "Hiển thị 3 / 5 dòng mẫu" in txt_ok

    invalid_res = {
        "valid": False,
        "validation_errors": [
            {
                "row_index": 0,
                "path": "$.total_amount",
                "field": "total_amount",
                "rule_code": "CROSS_FIELD_MISMATCH",
                "message": "Tổng tiền không khớp tổng các dòng con",
            }
        ],
        "targets": [],
        "total_received": 1,
        "total_would_insert": 0,
        "total_would_update": 0,
        "total_would_delete": 0,
        "total_would_skip_stale": 0,
    }
    live_res = {
        "http_status": 200,
        "elapsed_ms": 42,
        "idempotency_key": "live-test-001",
        "oauth_token_exchanged": True,
        "response_body": {"ok": True, "batch_id": 99},
    }
    comp_422_live = render_dry_run_result_panel(invalid_res, live_result=live_res)
    txt_422 = _flatten_text(comp_422_live)
    assert "422 Lỗi dữ liệu" in txt_422
    assert "CROSS_FIELD_MISMATCH" in txt_422
    assert "Tổng tiền không khớp tổng các dòng con" in txt_422
    assert "HTTP 200" in txt_422
    assert "42 ms" in txt_422
    assert "live-test-001" in txt_422
    assert "Đã đổi OAuth2 Token" in txt_422
    assert '"batch_id": 99' in txt_422


# ---------------------------------------------------------------------------
# 8. Log detail panel
# ---------------------------------------------------------------------------


def test_render_log_detail_panel_empty_and_full() -> None:
    empty = render_log_detail_panel(None)
    assert "Chọn một dòng nhật ký" in _flatten_text(empty)

    detail = {
        "id": 123,
        "api_code": "O2C_SO_INGEST",
        "http_method": "POST",
        "execution_mode": "ASYNC",
        "status": "VALIDATION_FAILED",
        "http_status": 422,
        "idempotency_key": "idem-o2c-999",
        "received_at": "2026-04-10T02:30:00Z",
        "processed_at": "2026-04-10T02:30:05Z",
        "retry_count": 2,
        "duration_ms": 85,
        "payload_bytes": 512000,
        "rows_received": 10,
        "rows_inserted": 0,
        "rows_updated": 0,
        "rows_deleted": 0,
        "rows_skipped_stale": 0,
        "error_code": "VALIDATION_ERROR",
        "error_message": "Dữ liệu đầu vào không hợp lệ",
        "validation_errors": [
            {
                "row_index": 1,
                "path": "$.lines[1].qty",
                "field": "qty",
                "rule_code": "MIN_VALUE",
                "message": "Số lượng phải lớn hơn 0",
            }
        ],
        "request_headers": {"authorization": "***", "x-reconhub-signature": "***"},
        "payload_preview": '{"order_no": "SO-01"}',
        "payload_truncated": True,
        "response_body": {"ok": False, "code": "VALIDATION_ERROR"},
    }
    comp = render_log_detail_panel(detail)
    txt = _flatten_text(comp)
    assert "#123" in txt
    assert "O2C_SO_INGEST" in txt
    assert "Lỗi dữ liệu (422)" in txt
    assert "HTTP 422" in txt
    assert "10/04/2026 09:30:00" in txt
    assert "10/04/2026 09:30:05" in txt
    assert "Đã rút gọn hiển thị" in txt
    assert "MIN_VALUE" in txt
    assert '"authorization": "***"' in txt
    assert '"order_no": "SO-01"' in txt


# ---------------------------------------------------------------------------
# 9. Static guards (CAND-UI-004, UI-001, zero hex colors)
# ---------------------------------------------------------------------------


def test_builders_guards_zero_body_ids_zero_hex_zero_cross_page_imports() -> None:
    src = BUILDERS_PY.read_text(encoding="utf-8")

    # CAND-UI-004: zero IDs ending in -body
    assert not re.search(r"""["'][a-zA-Z0-9_-]+-body["']""", src)

    # Zero hex color literals in Python UI component
    assert not re.search(r"""#[0-9a-fA-F]{3,8}\b""", src)

    # UI-001: zero cross-page imports (AST check)
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("app.ui.pages")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("app.ui.pages")

    # Also verify CSS .ia-* section has zero hardcoded hex colors
    css_text = CUSTOM_CSS.read_text(encoding="utf-8")
    marker = "/* === Inbound Data API Studio (/inbound-apis — Task 1016) === */"
    assert marker in css_text
    ia_css = css_text.split(marker, 1)[1]
    assert not re.search(r"""#[0-9a-fA-F]{3,8}\b""", ia_css)
