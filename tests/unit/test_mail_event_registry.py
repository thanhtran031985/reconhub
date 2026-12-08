"""Unit tests for Mail Event Registry."""

from __future__ import annotations

from app.engine.mail_event_registry import (
    EVENT_BATCH_RUN,
    extract_variable_keys,
    get_allowed_variable_keys,
    get_event_definition,
    get_sample_payload,
    list_event_definitions,
    validate_text_variables,
)


def test_list_and_get_event_definitions():
    events = list_event_definitions()
    assert len(events) >= 4
    codes = {e.code for e in events}
    assert "BATCH_RUN_COMPLETED" in codes
    assert "REPORT_EXPORT_COMPLETED" in codes
    assert "TEMPLATE_LIST_EXPORT" in codes
    assert "GENERAL_EXPORT" in codes

    assert get_event_definition("BATCH_RUN_COMPLETED") == EVENT_BATCH_RUN
    assert get_event_definition("NON_EXISTING") is None


def test_event_variables_and_allowed_keys():
    batch_keys = get_allowed_variable_keys("BATCH_RUN_COMPLETED")
    assert "actor.name" in batch_keys
    assert "batch.name" in batch_keys
    assert "summary.failed" in batch_keys
    assert "links.result" in batch_keys

    report_keys = get_allowed_variable_keys("REPORT_EXPORT_COMPLETED")
    assert "export.filename" in report_keys
    assert "export.rows" in report_keys


def test_extract_variable_keys():
    text = "Xin chào {{ actor.name }}, mã phiên {{batch.run_code}} có {{ summary.failed }} lỗi."
    keys = extract_variable_keys(text)
    assert keys == ["actor.name", "batch.run_code", "summary.failed"]

    empty_keys = extract_variable_keys("Không có biến nào ở đây.")
    assert empty_keys == []


def test_validate_text_variables():
    # Đúng schema
    valid_text = "Chào {{actor.name}}, kết quả: {{summary.total}}"
    violations = validate_text_variables(valid_text, "BATCH_RUN_COMPLETED")
    assert violations == []

    # Biến không thuộc event
    invalid_text = "Chào {{actor.name}}, file: {{export.filename}}, foo: {{unknown_var}}"
    violations = validate_text_variables(invalid_text, "BATCH_RUN_COMPLETED")
    assert "export.filename" in violations
    assert "unknown_var" in violations


def test_sample_payload_scenarios():
    for event_code in ["BATCH_RUN_COMPLETED", "REPORT_EXPORT_COMPLETED", "TEMPLATE_LIST_EXPORT", "GENERAL_EXPORT"]:
        success = get_sample_payload(event_code, "success")
        error = get_sample_payload(event_code, "error")
        empty = get_sample_payload(event_code, "empty")

        assert isinstance(success, dict) and len(success) > 0
        assert isinstance(error, dict) and len(error) > 0
        assert isinstance(empty, dict) and len(empty) > 0

    # Fallback to success when unknown scenario
    default = get_sample_payload("BATCH_RUN_COMPLETED", "unknown_scenario")
    assert default == get_sample_payload("BATCH_RUN_COMPLETED", "success")


def test_v2_mail_event_contracts_complete():
    from app.schemas.mail_events import (
        MailEventContract,
        MailTokenSpec,
        get_mail_event_contract,
        list_mail_event_contracts,
    )

    contracts = list_mail_event_contracts()
    codes = {c.code for c in contracts}
    expected_codes = {
        "BATCH_RUN_COMPLETED",
        "REPORT_EXPORT_COMPLETED",
        "TEMPLATE_LIST_EXPORT",
        "USER_LIST_EXPORT",
        "USER_CREATED",
        "PASSWORD_RESET",
        "GENERAL_EXPORT",
    }
    assert expected_codes.issubset(codes)
    assert len(contracts) == 7

    for code in expected_codes:
        contract = get_mail_event_contract(code)
        assert isinstance(contract, MailEventContract)
        assert contract.default_subject.strip() != ""
        assert set(contract.scenarios.keys()) == {"success", "error", "empty"}
        assert len(contract.tokens) > 0
        assert all(isinstance(t, MailTokenSpec) for t in contract.tokens)

    report_contract = get_mail_event_contract("REPORT_EXPORT_COMPLETED")
    assert report_contract is not None and report_contract.supports_table is False

    pw_contract = get_mail_event_contract("PASSWORD_RESET")
    assert pw_contract is not None
    assert pw_contract.supports_table is False
    pw_keys = {t.key for t in pw_contract.tokens}
    assert {
        "user.full_name",
        "user.username",
        "reset_ttl_minutes",
        "links.reset",
        "links.login",
        "system.app_name",
        "created_at",
    }.issubset(pw_keys)

    assert get_mail_event_contract("UNKNOWN_EVENT_CODE") is None


def test_build_mail_context_flattening_and_pydantic():
    from pydantic import BaseModel

    from app.schemas.mail_events import build_mail_context

    class SampleUserPayload(BaseModel):
        user: dict[str, object]
        items: list[dict[str, str]]

    payload = SampleUserPayload(
        user={"username": "ann", "full_name": "Ann Nguyen"},
        items=[{"username": "ann", "full_name": "Ann Nguyen"}],
    )
    ctx = build_mail_context("USER_CREATED", payload=payload)

    # Nested dict được trải phẳng thành cả prefix.field và alias ngắn
    assert ctx["user.username"] == "ann"
    assert ctx["username"] == "ann"
    assert ctx["user.full_name"] == "Ann Nguyen"
    assert ctx["full_name"] == "Ann Nguyen"
    # Mảng giữ nguyên
    assert isinstance(ctx["items"], list) and len(ctx["items"]) == 1
    # Giá trị mặc định an toàn
    assert ctx["system.app_name"] == "ReconHub"
    assert ctx["links.login"] == "/login"

    # Với key đã dạng dotted cũng tự bổ sung alias ngắn nếu chưa có ở cấp gốc
    ctx_dotted = build_mail_context(
        "PASSWORD_RESET",
        payload={"user.username": "bob", "username": "root_bob", "links.reset": "/reset?t=1"},
        scenario="success",
    )
    assert ctx_dotted["user.username"] == "bob"
    assert ctx_dotted["username"] == "root_bob"
    assert ctx_dotted["links.reset"] == "/reset?t=1"
    assert ctx_dotted["reset_ttl_minutes"] == 20


def test_introspect_tokens_for_event_groups_and_hides_sensitive():
    from app.engine.mail_token_inspector import SENSITIVE_COLUMNS, introspect_tokens_for_event

    grouped = introspect_tokens_for_event("USER_CREATED")
    assert set(grouped.keys()) == {"event_fields", "table_fields", "system_fields"}

    event_fields = grouped["event_fields"]
    table_fields = grouped["table_fields"]
    system_fields = grouped["system_fields"]

    event_keys = {f["key"] for f in event_fields}
    table_keys = {f["key"] for f in table_fields}
    system_keys = {f["key"] for f in system_fields}

    # Biến đặc thù của USER_CREATED nằm ở event_fields với nhãn sạch, category="event"
    assert "user.username" in event_keys
    assert "user.temp_password" in event_keys
    for f in event_fields:
        assert f["category"] == "event"
        assert "{{" not in f["label"]

    # table_fields không trùng key với event_fields và không lộ cột nhạy cảm
    assert event_keys.isdisjoint(table_keys)
    assert "user.last_login_at" in table_keys
    all_exposed_upper = {
        k.split(".")[-1].upper() for k in (event_keys | table_keys | system_keys)
    }
    assert all_exposed_upper.isdisjoint(SENSITIVE_COLUMNS)

    # system_fields chứa biến hệ thống & links.*
    assert "system.app_name" in system_keys
    assert "links.login" in system_keys
    assert "created_at" in system_keys

