"""Unit tests cho Universal Webhook Event Bus (Bước 1 task 125).

Kiểm chứng:
- Danh mục Domain Events & Audit Domain Groups
- Chuẩn hóa canonical entity (bí danh tiền tố RECON_)
- Validate pattern & chặn injection
- Khớp exact / wildcard / alias RECON_ & phân tách namespace AUDIT.* vs Domain Events
- Bộ lọc nội dung field_equals (parse / format / validate / matches_payload_conditions)
- Danh mục gom nhóm DMC MultiSelect (loại trừ bảng webhook nội bộ, cấm trùng value)
- Gợi ý biến {{...}}, sinh envelope mẫu & biến đổi TEAMS_CARD / SLACK_CHAT / CUSTOM_JSON
"""

from __future__ import annotations

import pytest
from flask import Flask

from app.core.config import build_public_url, get_public_base_url, get_settings
from app.engine.webhook_events import (
    AUDIT_DOMAIN_GROUPS,
    DOMAIN_EVENT_CATALOG,
    DOMAIN_EVENT_TYPES,
    MAX_FIELD_EQUALS_KEY_LEN,
    MAX_FIELD_EQUALS_PAIRS,
    MAX_FIELD_EQUALS_VAL_LEN,
    build_audit_sample_envelope,
    build_grouped_event_catalog,
    canonicalize_audit_entity,
    format_field_equals_text,
    get_event_variable_hints,
    is_valid_emitted_event_type,
    matches_event_pattern,
    matches_payload_conditions,
    parse_field_equals_text,
    validate_field_equals_map,
    validate_webhook_event_pattern,
)
from app.engine.webhook_payload import build_sample_preview_envelope, transform_outbound_payload

_SENSITIVE_KEYS = ("password", "secret", "token", "_enc", "api_key", "private_key", "authorization", "cookie")


def _assert_no_sensitive_keys(obj: object) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower()
            assert not any(tok in kl for tok in _SENSITIVE_KEYS), f"Phát hiện khóa nhạy cảm trong mẫu: {k}"
            _assert_no_sensitive_keys(v)
    elif isinstance(obj, list):
        for item in obj:
            _assert_no_sensitive_keys(item)


class TestCatalogAndCanonicalEntity:
    def test_domain_event_types_and_catalog(self) -> None:
        expected = (
            "RECON_RUN_COMPLETED",
            "RECON_MISMATCH_DETECTED",
            "BATCH_RUN_COMPLETED",
            "INGEST_COMPLETED",
            "INGEST_FAILED",
            "REPORT_EXPORT_READY",
            "REPORT_EXPORT_FAILED",
            "OCR_DOC_APPROVED",
            "OCR_DOC_READY",
        )
        assert DOMAIN_EVENT_TYPES == expected
        assert [item["value"] for item in DOMAIN_EVENT_CATALOG] == list(expected)
        for item in DOMAIN_EVENT_CATALOG:
            assert item["label"].strip()
            assert "!" not in item["label"]

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("RECON_DATA_SOURCE", "DATA_SOURCE"),
            ("  recon_rpt_export  ", "RPT_EXPORT"),
            ("RECON_USER", "USER"),
            ("USER", "USER"),
            ("DATA_SOURCE", "DATA_SOURCE"),
            ("RECON_", "RECON_"),
            ("recon_a", "A"),
        ],
    )
    def test_canonicalize_audit_entity(self, raw: str, expected: str) -> None:
        assert canonicalize_audit_entity(raw) == expected


class TestPatternValidationAndMatching:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("RECON_RUN_COMPLETED", "RECON_RUN_COMPLETED"),
            ("  report_export_ready  ", "REPORT_EXPORT_READY"),
            ("report_export_failed", "REPORT_EXPORT_FAILED"),
            ("batch_run_completed", "BATCH_RUN_COMPLETED"),
            ("AUDIT.*", "AUDIT.*"),
            (" audit.* ", "AUDIT.*"),
            ("AUDIT.USER.*", "AUDIT.USER.*"),
            ("audit.recon_rpt_export.*", "AUDIT.RECON_RPT_EXPORT.*"),
            ("AUDIT.USER.CREATE_USER", "AUDIT.USER.CREATE_USER"),
            ("audit.recon_data_source.update_2", "AUDIT.RECON_DATA_SOURCE.UPDATE_2"),
        ],
    )
    def test_validate_webhook_event_pattern_accepts_valid(self, raw: str, expected: str) -> None:
        assert validate_webhook_event_pattern(raw) == expected

    @pytest.mark.parametrize(
        "bad_pattern",
        [
            "",
            "   ",
            "UNKNOWN_DOMAIN_EVENT",
            "*",
            "AUDIT",
            "AUDIT.",
            "AUDIT..*",
            "AUDIT.*.*",
            "AUDIT.USER.*.*",
            "AUDIT.USER.CREATE.EXTRA",
            "AUDIT.1USER.CREATE",
            "AUDIT.U.CREATE",
            "AUDIT.USER.A",
            "AUDIT." + "A" * 65 + ".*",
            "AUDIT.USER." + "A" * 65,
            "AUDIT.USER.CREATE; DROP TABLE RECON_USER",
            "AUDIT.USER.(.*)+",
            "AUDIT.USER.CREATE\nADMIN",
            "AUDIT.USER CREATE",
            "RECON_RUN_COMPLETED.*",
            "AUDIT._PRIVATE.READ",
            "AUDIT.USER._DELETE",
        ],
    )
    def test_validate_webhook_event_pattern_rejects_invalid(self, bad_pattern: str) -> None:
        with pytest.raises(ValueError):
            validate_webhook_event_pattern(bad_pattern)

    def test_is_valid_emitted_event_type(self) -> None:
        for ev in DOMAIN_EVENT_TYPES:
            assert is_valid_emitted_event_type(ev) is True
            assert is_valid_emitted_event_type(ev.lower()) is True
        assert is_valid_emitted_event_type("AUDIT.USER.CREATE_USER") is True
        assert is_valid_emitted_event_type("audit.recon_rpt_export.execute_export") is True

        # Wildcard không bao giờ là sự kiện được phát ra
        assert is_valid_emitted_event_type("AUDIT.*") is False
        assert is_valid_emitted_event_type("AUDIT.USER.*") is False
        assert is_valid_emitted_event_type("") is False
        assert is_valid_emitted_event_type("UNKNOWN_EVENT") is False
        assert is_valid_emitted_event_type("AUDIT.USER.CREATE;DROP") is False

    def test_matches_event_pattern_exact_wildcard_and_recon_alias(self) -> None:
        # Exact Domain Event
        assert matches_event_pattern(["REPORT_EXPORT_READY"], "REPORT_EXPORT_READY") is True
        assert matches_event_pattern(["report_export_ready"], "REPORT_EXPORT_READY") is True
        assert matches_event_pattern(["REPORT_EXPORT_READY"], "REPORT_EXPORT_FAILED") is False

        # Wildcard toàn cục AUDIT.* khớp mọi sự kiện Audit
        assert matches_event_pattern(["AUDIT.*"], "AUDIT.USER.CREATE_USER") is True
        assert matches_event_pattern(["AUDIT.*"], "AUDIT.FUTURE_MODULE.RUN_JOB") is True

        # Phân tách namespace: AUDIT.* KHÔNG BAO GIỜ khớp với Domain Events
        for domain_ev in DOMAIN_EVENT_TYPES:
            assert matches_event_pattern(["AUDIT.*"], domain_ev) is False

        # Bí danh tiền tố RECON_ hai chiều cho wildcard & exact
        assert matches_event_pattern(["AUDIT.DATA_SOURCE.*"], "AUDIT.RECON_DATA_SOURCE.UPDATE") is True
        assert matches_event_pattern(["AUDIT.RECON_DATA_SOURCE.*"], "AUDIT.DATA_SOURCE.DELETE") is True
        assert matches_event_pattern(["AUDIT.DATA_SOURCE.UPDATE"], "AUDIT.RECON_DATA_SOURCE.UPDATE") is True
        assert matches_event_pattern(["AUDIT.DATA_SOURCE.UPDATE"], "AUDIT.RECON_DATA_SOURCE.DELETE") is False
        assert matches_event_pattern(["AUDIT.RECON_RPT_EXPORT.*"], "AUDIT.RPT_EXPORT.EXECUTE_EXPORT") is True
        assert matches_event_pattern(["AUDIT.RECON_RPT_EXPORT.*"], "AUDIT.RECON_REPORT.CREATE") is False

        # Biên rỗng
        assert matches_event_pattern([], "AUDIT.USER.CREATE_USER") is False
        assert matches_event_pattern(["AUDIT.*"], "") is False


class TestFieldEqualsFilter:
    def test_parse_and_format_field_equals_text(self) -> None:
        assert parse_field_equals_text(None) is None
        assert parse_field_equals_text("") is None
        assert parse_field_equals_text("   , \n ") is None

        parsed = parse_field_equals_text("new_data.status=DONE, actor=admin\nnew_data.format=XLSX")
        assert parsed == {
            "new_data.status": "DONE",
            "actor": "admin",
            "new_data.format": "XLSX",
        }
        formatted = format_field_equals_text(parsed)
        assert formatted == "new_data.status=DONE, actor=admin, new_data.format=XLSX"
        assert parse_field_equals_text(formatted) == parsed
        assert format_field_equals_text(None) == ""
        assert format_field_equals_text({}) == ""

        # Giá trị có thể chứa dấu '='
        assert parse_field_equals_text("new_data.expr=a=b") == {"new_data.expr": "a=b"}

    @pytest.mark.parametrize(
        "bad_text",
        [
            "missing_equals",
            "=only_value",
            "_secret=1",
            "new_data._private=1",
            ".leading_dot=1",
            "trailing_dot.=1",
            "double..dot=1",
            "bad key=1",
            "key;drop=1",
            "1digit_start=1",
        ],
    )
    def test_parse_field_equals_text_rejects_invalid_syntax(self, bad_text: str) -> None:
        with pytest.raises(ValueError):
            parse_field_equals_text(bad_text)

    def test_field_equals_limits(self) -> None:
        too_many = ", ".join(f"k{i}=v{i}" for i in range(MAX_FIELD_EQUALS_PAIRS + 1))
        with pytest.raises(ValueError):
            parse_field_equals_text(too_many)

        long_key = "a" * (MAX_FIELD_EQUALS_KEY_LEN + 1)
        with pytest.raises(ValueError):
            validate_field_equals_map({long_key: "ok"})

        long_val = "x" * (MAX_FIELD_EQUALS_VAL_LEN + 1)
        with pytest.raises(ValueError):
            validate_field_equals_map({"new_data.status": long_val})

        # Giá trị rỗng map -> None
        assert validate_field_equals_map({}) is None
        assert validate_field_equals_map(None) is None

    def test_matches_payload_conditions(self) -> None:
        payload = {
            "actor": "admin",
            "row_count": 4820,
            "new_data": {
                "status": "DONE",
                "is_active": True,
                "is_archived": False,
                "deleted_at": None,
                "_hidden": "secret",
            },
            "_internal": "no",
        }

        assert matches_payload_conditions(payload, None) is True
        assert matches_payload_conditions(payload, {}) is True
        assert matches_payload_conditions(payload, {"new_data.status": "done", "actor": "ADMIN"}) is True
        assert matches_payload_conditions(payload, {"row_count": "4820"}) is True
        assert matches_payload_conditions(payload, {"new_data.is_active": "true"}) is True
        assert matches_payload_conditions(payload, {"new_data.is_archived": "FALSE"}) is True
        assert matches_payload_conditions(payload, {"new_data.is_active": "1"}) is False
        assert matches_payload_conditions(payload, {"new_data.deleted_at": "null"}) is True
        assert matches_payload_conditions(payload, {"new_data.deleted_at": ""}) is True
        assert matches_payload_conditions(payload, {"new_data.deleted_at": None}) is True
        assert matches_payload_conditions(payload, {"new_data.deleted_at": "none"}) is False

        # Thiếu khóa -> False kể cả khi expected là null/""
        assert matches_payload_conditions(payload, {"new_data.missing": "null"}) is False
        assert matches_payload_conditions(payload, {"new_data.missing": ""}) is False

        # Chặn tuyệt đối segment bắt đầu bằng '_'
        assert matches_payload_conditions(payload, {"_internal": "no"}) is False
        assert matches_payload_conditions(payload, {"new_data._hidden": "secret"}) is False

        # AND toàn bộ điều kiện
        assert matches_payload_conditions(payload, {"new_data.status": "DONE", "actor": "other"}) is False


class TestGroupedCatalogHintsAndSamples:
    def test_build_grouped_event_catalog_dedup_and_excludes_webhook_tables(self) -> None:
        observed = [
            ("USER", "CREATE_USER"),
            ("USER", "CREATE_USER"),  # trùng lặp
            ("RECON_RPT_EXPORT", "EXECUTE_EXPORT"),
            ("RECON_DATA_SOURCE", "TEST_CONN"),
            ("CUSTOM_LEDGER", "APPROVE_ENTRY"),
            # Các bảng nội bộ webhook bắt buộc phải bị loại bỏ
            ("RECON_WEBHOOK_OUTBOX", "DELIVER"),
            ("RECON_WEBHOOK_SUBSCRIPTION", "CREATE"),
            ("RECON_WEBHOOK_ENDPOINT", "PING"),
            ("RECON_WEBHOOK_INBOX", "RECEIVE"),
        ]
        groups = build_grouped_event_catalog(observed)
        assert groups[0]["group"] == "Sự kiện nghiệp vụ chuẩn"
        assert [it["value"] for it in groups[0]["items"]] == list(DOMAIN_EVENT_TYPES)

        all_values: list[str] = []
        for grp in groups:
            assert grp["group"]
            assert grp["items"]
            for it in grp["items"]:
                assert "value" in it and "label" in it
                assert "!" not in it["label"]
                all_values.append(it["value"])

        # Bất biến bắt buộc của DMC MultiSelect: không trùng bất kỳ value nào
        assert len(all_values) == len(set(all_values))

        value_set = set(all_values)
        # Có đủ các pattern chuẩn từ AUDIT_DOMAIN_GROUPS
        for std_grp in AUDIT_DOMAIN_GROUPS:
            for item in std_grp["items"]:
                assert item["value"] in value_set

        # Có sự kiện tự phát hiện hợp lệ
        assert "AUDIT.USER.CREATE_USER" in value_set
        assert "AUDIT.RECON_RPT_EXPORT.EXECUTE_EXPORT" in value_set
        assert "AUDIT.RECON_DATA_SOURCE.TEST_CONN" in value_set
        assert "AUDIT.CUSTOM_LEDGER.APPROVE_ENTRY" in value_set

        # Sự kiện của thực thể chưa có nhóm rơi vào nhóm tự phát hiện
        other_groups = [g for g in groups if "tự phát hiện" in g["group"]]
        assert len(other_groups) == 1
        assert [it["value"] for it in other_groups[0]["items"]] == ["AUDIT.CUSTOM_LEDGER.APPROVE_ENTRY"]

        # Loại trừ tuyệt đối bảng webhook nội bộ
        assert not any("WEBHOOK_" in v for v in value_set)

    def test_get_event_variable_hints(self) -> None:
        assert "{{data.export_id}}" in get_event_variable_hints("REPORT_EXPORT_READY")
        assert "{{data.download_path}}" in get_event_variable_hints("REPORT_EXPORT_READY")
        assert "{{data.error_message}}" in get_event_variable_hints("REPORT_EXPORT_FAILED")
        assert "{{data.batch_id}}" in get_event_variable_hints("BATCH_RUN_COMPLETED")
        assert "{{data.done_items}}" in get_event_variable_hints("BATCH_RUN_COMPLETED")
        assert "{{data.discrepancy_count}}" in get_event_variable_hints("RECON_MISMATCH_DETECTED")
        assert "{{data.inserted_rows}}" in get_event_variable_hints("INGEST_COMPLETED")
        assert "{{data.error_code}}" in get_event_variable_hints("INGEST_FAILED")
        for audit_ev in ("AUDIT.*", "AUDIT.USER.*", "AUDIT.USER.CREATE_USER"):
            hints = get_event_variable_hints(audit_ev)
            assert "{{data.entity}}" in hints
            assert "{{data.action}}" in hints
            assert "{{data.actor}}" in hints
            assert "{{data.new_data}}" in hints

    @pytest.mark.parametrize(
        ("pattern", "expected_entity"),
        [
            ("AUDIT.*", "USER"),
            ("AUDIT.USER.*", "USER"),
            ("AUDIT.USER.CREATE_USER", "USER"),
            ("AUDIT.ISSUE.UPDATE_ISSUE", "ISSUE"),
            ("AUDIT.RECON_RPT_EXPORT.EXECUTE_EXPORT", "RECON_RPT_EXPORT"),
            ("AUDIT.CUSTOM_MODULE.SYNC_DATA", "CUSTOM_MODULE"),
        ],
    )
    def test_build_audit_sample_envelope(self, pattern: str, expected_entity: str) -> None:
        env = build_audit_sample_envelope(pattern)
        assert env["event_type"].startswith(f"AUDIT.{expected_entity}.")
        assert is_valid_emitted_event_type(env["event_type"]) is True
        data = env["data"]
        assert data["entity"] == expected_entity
        assert data["actor"]
        assert data["entity_id"]
        assert isinstance(data["new_data"], dict)
        _assert_no_sensitive_keys(env)


class TestPayloadFormattingAndPreview:
    def test_sample_preview_envelopes_for_all_events(self) -> None:
        exp_ready = build_sample_preview_envelope("REPORT_EXPORT_READY")
        assert exp_ready["event_type"] == "REPORT_EXPORT_READY"
        for required_key in (
            "export_id",
            "run_id",
            "report_id",
            "report_code",
            "report_name",
            "format",
            "row_count",
            "part_count",
            "file_size",
            "created_by",
            "download_path",
        ):
            assert required_key in exp_ready["data"]
        assert exp_ready["data"]["download_path"] == build_public_url("/download/report-export/88")
        assert exp_ready["data"]["download_path"].startswith(("http://", "https://"))

        exp_failed = build_sample_preview_envelope("REPORT_EXPORT_FAILED")
        assert exp_failed["event_type"] == "REPORT_EXPORT_FAILED"
        assert exp_failed["data"]["error_message"]

        batch_done = build_sample_preview_envelope("BATCH_RUN_COMPLETED")
        assert batch_done["event_type"] == "BATCH_RUN_COMPLETED"
        assert batch_done["data"]["status"] == "DONE"

        ingest_failed = build_sample_preview_envelope("INGEST_FAILED")
        assert ingest_failed["event_type"] == "INGEST_FAILED"
        assert ingest_failed["data"]["error_message"]

        audit_env = build_sample_preview_envelope("AUDIT.USER.CREATE_USER")
        assert audit_env["event_type"] == "AUDIT.USER.CREATE_USER"
        assert audit_env["data"]["entity"] == "USER"
        assert audit_env["data"]["action"] == "CREATE_USER"

        for env in (exp_ready, exp_failed, batch_done, ingest_failed, audit_env):
            _assert_no_sensitive_keys(env)

    def test_teams_and_slack_render_for_report_export_batch_and_audit(self) -> None:
        # 1. REPORT_EXPORT_READY
        env_ready = build_sample_preview_envelope("REPORT_EXPORT_READY")
        teams_ready = transform_outbound_payload(env_ready, payload_mode="TEAMS_CARD")
        slack_ready = transform_outbound_payload(env_ready, payload_mode="SLACK_CHAT")
        assert teams_ready["@type"] == "MessageCard"
        assert "!" not in teams_ready["title"] and "!" not in teams_ready["text"]
        assert "RPT_DOANH_THU_THANG" in teams_ready["text"]
        assert "XLSX" in teams_ready["text"]
        assert "4820" in teams_ready["text"]
        assert env_ready["data"]["download_path"].startswith(("http://", "https://"))
        assert env_ready["data"]["download_path"] in teams_ready["text"]
        assert "/download/report-export/88" in teams_ready["text"]
        assert "admin" in teams_ready["text"]
        assert "RPT_DOANH_THU_THANG" in slack_ready["text"]

        # 2. REPORT_EXPORT_FAILED
        env_fail = build_sample_preview_envelope("REPORT_EXPORT_FAILED")
        teams_fail = transform_outbound_payload(env_fail, payload_mode="TEAMS_CARD")
        assert teams_fail["themeColor"] == "D13438"
        assert "RPT_DOANH_THU_THANG" in teams_fail["text"]
        assert env_fail["data"]["error_message"] in teams_fail["text"]
        assert "!" not in teams_fail["title"] and "!" not in teams_fail["text"]

        # 3. BATCH_RUN_COMPLETED theo 3 trạng thái DONE / PARTIAL / FAILED
        for st, done_n, fail_n, expected_color in (
            ("DONE", 10, 0, "107C41"),
            ("PARTIAL", 10, 2, "D83B01"),
            ("FAILED", 0, 2, "D13438"),
        ):
            env_b = build_sample_preview_envelope("BATCH_RUN_COMPLETED")
            env_b["data"]["status"] = st
            env_b["data"]["done_items"] = done_n
            env_b["data"]["failed_items"] = fail_n
            card = transform_outbound_payload(env_b, payload_mode="TEAMS_CARD")
            assert card["themeColor"] == expected_color
            assert f"Trạng thái: {st}" in card["text"]
            assert f"Thành công: {done_n}, Lỗi: {fail_n}" in card["text"]
            assert "!" not in card["title"] and "!" not in card["text"]

        # 4. AUDIT.USER.CREATE_USER
        env_audit = build_sample_preview_envelope("AUDIT.USER.CREATE_USER")
        teams_audit = transform_outbound_payload(env_audit, payload_mode="TEAMS_CARD")
        slack_audit = transform_outbound_payload(env_audit, payload_mode="SLACK_CHAT")
        assert "USER" in teams_audit["title"]
        assert "CREATE_USER" in teams_audit["title"]
        assert "admin" in teams_audit["text"]
        assert "42" in teams_audit["text"]
        assert "!" not in teams_audit["title"] and "!" not in teams_audit["text"]
        assert "USER" in slack_audit["text"]

    def test_custom_json_passthrough_without_extra_keys(self) -> None:
        # API-001: giữ nguyên vẹn cấu trúc người dùng khai báo, không tự ý ghi đè/thêm trường
        tpl_export = (
            '{"ev": "{{event_type}}", "code": "{{data.report_code}}", '
            '"rows": {{data.row_count | 0}}, "dl": "{{data.download_path}}"}'
        )
        out_export = transform_outbound_payload(
            build_sample_preview_envelope("REPORT_EXPORT_READY"),
            payload_mode="CUSTOM_JSON",
            payload_template=tpl_export,
        )
        assert set(out_export.keys()) == {"ev", "code", "rows", "dl"}
        assert out_export["ev"] == "REPORT_EXPORT_READY"
        assert out_export["code"] == "RPT_DOANH_THU_THANG"
        assert out_export["rows"] == 4820
        assert out_export["dl"] == build_public_url("/download/report-export/88")

        tpl_audit = '{"who": "{{data.actor}}", "action": "{{data.action}}", "after": {{data.new_data}}}'
        out_audit = transform_outbound_payload(
            build_sample_preview_envelope("AUDIT.USER.CREATE_USER"),
            payload_mode="CUSTOM_JSON",
            payload_template=tpl_audit,
        )
        assert set(out_audit.keys()) == {"who", "action", "after"}
        assert out_audit["who"] == "admin"
        assert out_audit["action"] == "CREATE_USER"
        assert out_audit["after"]["username"] == "nguyenvana"

    def test_public_url_resolution_for_preview_and_helpers(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # 1. Cấu hình PUBLIC_BASE_URL (có dấu '/' cuối)
        monkeypatch.setenv("PUBLIC_BASE_URL", "https://reconhub.company.vn/")
        get_settings.cache_clear()
        try:
            assert get_public_base_url() == "https://reconhub.company.vn"
            env = build_sample_preview_envelope("REPORT_EXPORT_READY")
            assert env["data"]["download_path"] == "https://reconhub.company.vn/download/report-export/88"
            assert build_public_url("https://cdn.example.com/file.xlsx") == "https://cdn.example.com/file.xlsx"
            assert build_public_url("http://other.local/a") == "http://other.local/a"
        finally:
            get_settings.cache_clear()

        # 2. PUBLIC_BASE_URL rỗng (worker không có Flask request context) -> fallback localhost:<DASH_PORT>
        monkeypatch.setenv("PUBLIC_BASE_URL", "")
        monkeypatch.setenv("DASH_PORT", "8050")
        get_settings.cache_clear()
        try:
            assert get_public_base_url() == "http://localhost:8050"
            env_default = build_sample_preview_envelope("REPORT_EXPORT_READY")
            assert env_default["data"]["download_path"] == "http://localhost:8050/download/report-export/88"
        finally:
            get_settings.cache_clear()

        monkeypatch.setenv("PUBLIC_BASE_URL", "")
        monkeypatch.setenv("DASH_PORT", "9055")
        get_settings.cache_clear()
        try:
            assert get_public_base_url() == "http://localhost:9055"
            assert build_public_url("/download/report-export/42") == "http://localhost:9055/download/report-export/42"

            # 3. Khi có Flask request context và PUBLIC_BASE_URL rỗng -> dùng request.host_url
            app = Flask(__name__)
            with app.test_request_context(base_url="https://recon.internal.local:8443/webhooks"):
                assert get_public_base_url() == "https://recon.internal.local:8443"
                env_req = build_sample_preview_envelope("REPORT_EXPORT_READY")
                assert (
                    env_req["data"]["download_path"]
                    == "https://recon.internal.local:8443/download/report-export/88"
                )
        finally:
            get_settings.cache_clear()
