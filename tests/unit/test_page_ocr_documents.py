"""Unit tests giao diện OCR Document Studio (/ocr-documents) — Task 128."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

from app.core.context import Ctx
from app.schemas.errors import ServiceResult

ROOT = Path(__file__).resolve().parent.parent.parent
PAGE_PY = ROOT / "app" / "ui" / "pages" / "ocr_documents.py"
PAGE_JS = ROOT / "app" / "ui" / "assets" / "ocr_documents.js"
CUSTOM_CSS = ROOT / "app" / "ui" / "assets" / "custom.css"

_HEX_RE = re.compile(r"#[0-9a-fA-F]{3,6}\b")
_EMOJI_RE = re.compile(
    "["
    "\U0001f300-\U0001f9ff"
    "\U0001fa00-\U0001faff"
    "\u2600-\u27bf"
    "]"
)


def _collect_ids(node: Any) -> set[str]:
    ids: set[str] = set()
    if node is None:
        return ids
    if isinstance(node, (list, tuple)):
        for item in node:
            ids.update(_collect_ids(item))
        return ids
    cid = getattr(node, "id", None)
    if isinstance(cid, str):
        ids.add(cid)
    children = getattr(node, "children", None)
    if children is not None:
        ids.update(_collect_ids(children))
    return ids


def test_ocr_page_menu_code_and_layout_renders(monkeypatch: Any) -> None:
    import app.ui.pages.ocr_documents as page

    assert page.MENU_CODE == "ocr_documents"

    fake_ctx = Ctx(user_id=1, username="admin", full_name="Administrator", roles=("ADMIN",))
    monkeypatch.setattr(page, "get_current_ctx", lambda: fake_ctx)
    monkeypatch.setattr(page, "page_gate", lambda _ctx, _menu: None)
    monkeypatch.setattr(page, "has_role", lambda _ctx, *_roles: True)
    monkeypatch.setattr(
        page,
        "list_ocr_doc_types",
        lambda _ctx, **_kw: ServiceResult.success([{"id": 1, "code": "INVOICE", "name": "Hóa đơn GTGT"}]),
    )
    monkeypatch.setattr(page, "list_ocr_providers", lambda _ctx, **_kw: ServiceResult.success([]))
    monkeypatch.setattr(page, "list_active_dataset_options", lambda _ctx: ServiceResult.success([]))

    tree = page.layout()
    ids = _collect_ids(tree)

    expected_ids = {
        "ocr-main-tabs",
        "ocr-upload-files",
        "ocr-upload-doctype",
        "ocr-upload-provider",
        "ocr-upload-bg-worker",
        "ocr-btn-refresh",
        "ocr-btn-open-workflows",
        "ocr-processing-bar",
        "ocr-processing-label",
        "ocr-btn-expand-preview",
        "ocr-preview-modal",
        "ocr-preview-modal-content",
        "ocr-btn-open-trace-modal",
        "ocr-trace-modal",
        "ocr-trace-modal-content",
        "ocr-btn-expand-hdr-json",
        "ocr-btn-expand-line-json",
        "ocr-schema-editor-modal",
        "ocr-schema-editor-text",
        "ocr-btn-schema-format",
        "ocr-btn-schema-cancel",
        "ocr-btn-schema-save",
        "ocr-lines-schema-store",
        "ocr-filter-search",
        "ocr-filter-doctype",
        "ocr-filter-status",
        "ocr-filter-source-channel",
        "ocr-filter-date-from",
        "ocr-filter-date-to",
        "ocr-queue-status-bar",
        "ocr-queue-poll-interval",
        "ocr-btn-clear-filter",
        "ocr-doc-list-grid",
        "ocr-btn-save-doc",
        "ocr-btn-approve-doc",
        "ocr-btn-reject-doc",
        "ocr-btn-reprocess-doc",
        "ocr-btn-export-excel",
        "ocr-push-dataset-select",
        "ocr-btn-push-dataset",
        "ocr-btn-open-purge",
        "ocr-review-note",
        "ocr-btn-add-line",
        "ocr-btn-del-line",
        "ocr-lines-grid",
        "ocr-lines-draft-store",
        "ocr-purge-modal",
        "ocr-btn-cancel-purge",
        "ocr-btn-confirm-purge",
        "ocr-btn-new-doctype",
        "ocr-dt-code",
        "ocr-dt-name",
        "ocr-dt-desc",
        "ocr-dt-prompt-addendum",
        "ocr-dt-header-schema-json",
        "ocr-dt-line-schema-json",
        "ocr-dt-tolerance",
        "ocr-dt-ollama-text-model",
        "ocr-dt-ollama-light-model",
        "ocr-dt-ollama-vision-model",
        "ocr-dt-ollama-strategy",
        "ocr-dt-ollama-num-ctx",
        "ocr-dt-ollama-keep-alive",
        "ocr-dt-ollama-privacy",
        "ocr-btn-preview-prompt",
        "ocr-btn-save-doctype",
        "ocr-btn-del-doctype",
        "ocr-hints-grid",
        "ocr-hint-partner-key",
        "ocr-hint-partner-name",
        "ocr-hint-text",
        "ocr-btn-save-hint",
        "ocr-btn-del-hint",
        "ocr-prompt-preview-modal",
        "ocr-btn-new-provider",
        "ocr-pv-code",
        "ocr-pv-name",
        "ocr-pv-type",
        "ocr-pv-exec-mode",
        "ocr-pv-base-url",
        "ocr-pv-model-name",
        "ocr-pv-api-key",
        "ocr-pv-headers-json",
        "ocr-pv-timeout",
        "ocr-pv-priority",
        "ocr-pv-allow-private",
        "ocr-pv-is-default",
        "ocr-pv-is-active",
        "ocr-pv-ollama-panel",
        "ocr-btn-ollama-sync-models",
        "ocr-btn-ollama-unload",
        "ocr-pv-ollama-status",
        "ocr-pv-ollama-installed-select",
        "ocr-pv-ollama-keep-alive",
        "ocr-pv-ollama-privacy",
        "ocr-pv-ollama-vision-fallback",
        "ocr-pv-ollama-lightweight-fallback",
        "ocr-btn-ping-provider",
        "ocr-btn-save-provider",
        "ocr-btn-del-provider",
        # Tab 4: Kênh nạp tự động (Task 130)
        "ocr-channels-store",
        "ocr-selected-channel-id",
        "ocr-btn-new-channel",
        "ocr-channel-list-container",
        "ocr-channel-form-title",
        "ocr-btn-scan-channel-now",
        "ocr-btn-rotate-channel-key",
        "ocr-btn-save-channel",
        "ocr-btn-del-channel",
        "ocr-channel-scan-result",
        "ocr-ch-code",
        "ocr-ch-name",
        "ocr-ch-type",
        "ocr-ch-doctype",
        "ocr-ch-provider",
        "ocr-ch-dedup",
        "ocr-ch-watch-box",
        "ocr-ch-subpath",
        "ocr-ch-poll-interval",
        "ocr-ch-max-mb",
        "ocr-ch-api-box",
        "ocr-ch-api-key-status",
        "ocr-ch-curl-preview",
        "ocr-ch-allowed-exts",
        "ocr-ch-description",
        "ocr-ch-is-active",
        "ocr-channel-key-modal",
        "ocr-channel-key-modal-content",
        "ocr-btn-close-channel-key-modal",
    }
    missing = expected_ids - ids
    assert not missing, f"Thiếu component ID bắt buộc: {sorted(missing)}"


def test_ocr_page_redirects_when_unauthenticated(monkeypatch: Any) -> None:
    import app.ui.pages.ocr_documents as page

    monkeypatch.setattr(page, "get_current_ctx", lambda: None)
    monkeypatch.setattr(page, "page_gate", lambda _ctx, _menu: "/login")

    tree = page.layout()
    ids = _collect_ids(tree)
    assert "ocr-gate-redirect" in ids


def test_no_hardcoded_hex_in_ocr_page_and_css() -> None:
    py_src = PAGE_PY.read_text(encoding="utf-8")
    for idx, line in enumerate(py_src.splitlines(), start=1):
        if line.strip().startswith("#"):
            continue
        assert not _HEX_RE.search(line), f"Tìm thấy mã màu hex trong ocr_documents.py:{idx}: {line.strip()}"

    css_src = CUSTOM_CSS.read_text(encoding="utf-8")
    marker = "/* OCR Document Studio"
    alt_marker = "OCR Document Studio (/ocr-documents)"
    start = css_src.find(alt_marker)
    assert start != -1, "Không tìm thấy block CSS .ocr-* trong custom.css"
    ocr_css = css_src[start:]
    assert not _HEX_RE.search(ocr_css), "Block CSS .ocr-* không được chứa mã màu hex hardcode"
    assert ".mantine-Tabs-panel[data-active]" not in ocr_css, "Không dùng selector .mantine-Tabs-panel[data-active]"
    assert marker or alt_marker


def test_no_emoji_or_exclamation_in_ui_strings() -> None:
    py_src = PAGE_PY.read_text(encoding="utf-8")
    tree = ast.parse(py_src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            val = node.value
            assert not _EMOJI_RE.search(val), f"Không được dùng emoji trong UI: {val!r}"
            # Cho phép chuỗi biểu thức kỹ thuật không phải nhãn tiếng Việt, nhưng kiểm chặt mọi nhãn hiển thị
            if val != "!":
                assert "!" not in val, f"Không được dùng dấu chấm than trong nhãn UI: {val!r}"


def test_ocr_js_security_and_shared_tabulator_usage() -> None:
    js_src = PAGE_JS.read_text(encoding="utf-8")
    assert ".innerHTML" not in js_src, "ocr_documents.js không được dùng .innerHTML"
    assert "bindResizeAndSidebarRedraw" in js_src
    assert "ocr-lines-draft-store" in js_src


def test_ocr_detail_lock_sync_for_approved_in_progress_and_legacy_none(monkeypatch: Any) -> None:
    """Fix #3 UI sync: khóa chỉnh sửa & hiện banner đúng cho APPROVED và IN_PROGRESS, không khóa NONE."""
    import app.ui.pages.ocr_documents as page

    fake_ctx = Ctx(user_id=1, username="admin", full_name="Administrator", roles=("ADMIN",))
    monkeypatch.setattr(page, "get_current_ctx", lambda: fake_ctx)

    def _make_doc(approval_state: str, *, is_locked_for_edit: bool, review_status: str) -> dict[str, Any]:
        return {
            "id": 42,
            "row_version": 2,
            "file_name": "inv_042.pdf",
            "doc_type_code": "INVOICE",
            "source_channel": "WEB_UI",
            "review_status": review_status,
            "approval_state": approval_state,
            "confidence_score": 0.97,
            "header": {"invoice_no": "HD-042", "total_amount": "15000000"},
            "lines": [],
            "doc_type_schema": {
                "header_schema": [
                    {"name": "invoice_no", "label": "Số hóa đơn", "data_type": "string"},
                    {"name": "total_amount", "label": "Tổng tiền", "data_type": "decimal"},
                ],
                "line_schema": [],
            },
            "approval_timeline": {
                "is_locked_for_edit": is_locked_for_edit,
                "has_matching_policy": approval_state != "NONE",
                "direct_approve_allowed": approval_state == "NONE",
                "can_submit": False,
                "can_recall": False,
                "can_act_current_step": False,
            },
        }

    # 1. APPROVED qua quy trình nhiều cấp -> khóa toàn bộ form & nút, không sinh Alert khóa thừa
    monkeypatch.setattr(
        page,
        "get_ocr_doc_detail",
        lambda _ctx, _id: ServiceResult.success(
            _make_doc("APPROVED", is_locked_for_edit=True, review_status="APPROVED")
        ),
    )
    res_app = page.load_ocr_doc_detail_view(42, 1)
    hdr_fields_app = res_app[7]
    tracker_app = res_app[13]
    assert tracker_app == []  # Không có instance -> không hiện dòng diễn giải thừa
    assert "đã khóa chỉnh sửa dữ liệu" not in str(res_app)
    assert all(getattr(inp, "disabled", False) is True and getattr(inp, "readOnly", False) is True for inp in hdr_fields_app)
    # save, reprocess, purge, review_note, add_line, del_line (indices 27..32 sau khi bỏ alert thừa)
    assert res_app[27:33] == (True, True, True, True, True, True)

    # 2. IN_PROGRESS -> khóa toàn bộ form & nút, không sinh Alert khóa thừa
    monkeypatch.setattr(
        page,
        "get_ocr_doc_detail",
        lambda _ctx, _id: ServiceResult.success(
            _make_doc("IN_PROGRESS", is_locked_for_edit=True, review_status="NEEDS_REVIEW")
        ),
    )
    res_prog = page.load_ocr_doc_detail_view(42, 2)
    assert "đã khóa chỉnh sửa dữ liệu" not in str(res_prog)
    assert res_prog[27:33] == (True, True, True, True, True, True)

    # 3. Chứng từ chưa trình nhưng khớp quy trình -> không hiện dòng 'Sẵn sàng trình theo quy trình' và đưa nút Trình vào nhóm inline cùng hàng Lưu nháp
    doc_ready = _make_doc("NONE", is_locked_for_edit=False, review_status="NEEDS_REVIEW")
    doc_ready["approval_timeline"].update(
        {
            "has_matching_policy": True,
            "direct_approve_allowed": False,
            "can_submit": True,
            "matched_policy_name": "Quy trình duyệt Hóa đơn 2 cấp",
        }
    )
    monkeypatch.setattr(
        page,
        "get_ocr_doc_detail",
        lambda _ctx, _id: ServiceResult.success(doc_ready),
    )
    res_ready = page.load_ocr_doc_detail_view(42, 3)
    assert res_ready[13] == []  # Bỏ diễn giải thừa "Sẵn sàng trình theo quy trình: ..."
    assert res_ready[14] == "ocr-approval-inline-group"
    assert res_ready[15] == ""  # ocr-btn-approval-submit hiện cùng hàng Lưu nháp

    # 4. Chứng từ duyệt 1 bước cũ (approval_state == NONE) -> KHÔNG bị khóa
    monkeypatch.setattr(
        page,
        "get_ocr_doc_detail",
        lambda _ctx, _id: ServiceResult.success(
            _make_doc("NONE", is_locked_for_edit=False, review_status="APPROVED")
        ),
    )
    res_none = page.load_ocr_doc_detail_view(42, 4)
    hdr_fields_none = res_none[7]
    assert res_none[13] == []
    assert all(getattr(inp, "disabled", False) is False for inp in hdr_fields_none)
    assert res_none[27:33] == (False, False, False, False, False, False)


def test_open_approval_history_modal_from_toolbar_and_remount_guard(monkeypatch: Any) -> None:
    """Nút Quy trình duyệt tách callback riêng (đạt CAND-UI-005), mở Modal sơ đồ + Track Log và không tự bật khi remount."""
    from dash import no_update

    import app.ui.pages.ocr_documents as page

    op_ctx = Ctx(user_id=2, username="op_01", full_name="Operator", roles=("OPERATOR",))
    monkeypatch.setattr(page, "get_current_ctx", lambda: op_ctx)
    monkeypatch.setattr(page, "effective_menus", lambda _ctx: {"ocr_documents"})

    # 1. Chưa chọn chứng từ -> hiện Alert hướng dẫn
    opened_empty, title_empty, content_empty = page.open_approval_history_modal_from_toolbar(1, None)
    assert opened_empty is True
    assert "Quy trình phê duyệt chứng từ" in str(title_empty)
    assert "Vui lòng chọn một chứng từ" in str(content_empty)
    assert "Mở trang cấu hình quy trình" not in str(content_empty)

    # 2. Đã chọn chứng từ -> gọi get_entity_approval_timeline và dựng sơ đồ + Track Log
    monkeypatch.setattr(
        page,
        "get_entity_approval_timeline",
        lambda _ctx, _et, _eid: ServiceResult.success(
            {
                "instance": {
                    "policy_code": "WF_TEST",
                    "policy_name": "Quy trình test",
                    "policy_version": 1,
                    "round_no": 1,
                    "status": "IN_PROGRESS",
                    "submitted_by": "op_01",
                    "submitted_at": "2026-12-10T03:00:00+00:00",
                },
                "current_round_tasks": [
                    {
                        "round_no": 1,
                        "step_no": 1,
                        "step_name": "Kiểm soát",
                        "status": "PENDING",
                        "pending_approvers": ["rev_01"],
                        "created_at": "2026-12-10T03:00:00+00:00",
                    }
                ],
                "track_log": [
                    {
                        "round_no": 1,
                        "step_no": None,
                        "step_name": "Trình phê duyệt",
                        "event_type": "SUBMITTED",
                        "actor": "op_01",
                        "timestamp": "2026-12-10T03:00:00+00:00",
                        "detail": "Áp dụng quy trình WF_TEST (v1)",
                    }
                ],
            }
        ),
    )
    opened_doc, title_doc, content_doc = page.open_approval_history_modal_from_toolbar(
        1, {"id": 99, "file_name": "hoa_don_99.pdf"}
    )
    assert opened_doc is True
    assert "hoa_don_99.pdf" in str(title_doc)
    assert "Đang chờ phê duyệt (PENDING) tại Cấp 1: Kiểm soát" in str(content_doc)
    assert "Nhật ký tiến trình từng bước (Track Log)" in str(content_doc)

    # 3. Khi ocr-approval-open-modal vừa remount (n_clicks=None) -> không tự bật Modal
    assert page.open_approval_history_modal(None, {"id": 99, "file_name": "hoa_don_99.pdf"}) == (
        no_update,
        no_update,
        no_update,
    )
    assert page.open_approval_history_modal_from_toolbar(None, {"id": 99, "file_name": "hoa_don_99.pdf"}) == (
        no_update,
        no_update,
        no_update,
    )
