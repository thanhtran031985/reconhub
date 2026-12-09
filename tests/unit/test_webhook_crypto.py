"""Unit tests cho webhook signature/redaction/backoff engine và Pydantic webhook DTOs."""

from __future__ import annotations

import hashlib
import hmac
import time
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from app.engine.webhook_sig import (
    OUTBOX_BACKOFF_SCHEDULE_SEC,
    REDACTED_HEADER_VALUE,
    compute_outbox_backoff_seconds,
    redact_webhook_headers,
    sign_webhook_payload,
    verify_bearer_token,
    verify_webhook_hmac,
)
from app.schemas.webhook import (
    WEBHOOK_EVENT_TYPES,
    WebhookEndpointCreateDTO,
    WebhookEndpointResponse,
    WebhookEndpointUpdateDTO,
    WebhookEventFilter,
    WebhookSubscriptionCreateDTO,
    WebhookSubscriptionResponse,
    WebhookSubscriptionUpdateDTO,
)


class TestSignWebhookPayload:
    def test_known_hmac_sha256_vector(self) -> None:
        secret = "whsec_unit_test_key_01"
        ts = 1_700_000_000
        raw_body = b'{"event":"INGEST_COMPLETED","rows":42}'

        expected_hex = hmac.new(
            secret.encode("utf-8"),
            f"{ts}.".encode("utf-8") + raw_body,
            hashlib.sha256,
        ).hexdigest()

        sig = sign_webhook_payload(secret, ts, raw_body)
        assert sig == f"sha256={expected_hex}"
        assert len(sig) == 7 + 64

    def test_raw_bytes_sensitivity_and_empty_body(self) -> None:
        secret = "whsec_unit_test_key_01"
        ts = 1_700_000_123
        sig_compact = sign_webhook_payload(secret, ts, b'{"a":1}')
        sig_spaced = sign_webhook_payload(secret, ts, b'{"a": 1}')
        sig_empty = sign_webhook_payload(secret, ts, b"")

        assert sig_compact != sig_spaced
        assert sig_empty.startswith("sha256=")

    def test_rejects_empty_secret_or_bool_timestamp(self) -> None:
        with pytest.raises(ValueError):
            sign_webhook_payload("", 1_700_000_000, b"{}")
        with pytest.raises(ValueError):
            sign_webhook_payload("whsec_valid_secret", True, b"{}")


class TestVerifyWebhookHmac:
    def test_valid_signature_and_boundary_timestamps(self) -> None:
        secret = "whsec_inbound_secret_key"
        ts = 1_700_000_500
        body = '{"invoice":"HĐ-001","amount":"125000.50"}'.encode("utf-8")
        sig = sign_webhook_payload(secret, ts, body)

        # Exact timestamp match
        ok, err = verify_webhook_hmac(secret, body, sig, str(ts), now_ts=ts)
        assert ok is True
        assert err is None

        # Exact +300s and -300s boundaries are accepted
        ok_plus, err_plus = verify_webhook_hmac(secret, body, sig, str(ts), now_ts=ts + 300)
        assert ok_plus is True
        assert err_plus is None

        ok_minus, err_minus = verify_webhook_hmac(secret, body, sig, str(ts), now_ts=ts - 300)
        assert ok_minus is True
        assert err_minus is None

    def test_accepts_uppercase_hex_and_calls_compare_digest(self) -> None:
        secret = "whsec_inbound_secret_key"
        ts = 1_700_000_500
        body = b'{"ok":true}'
        sig = sign_webhook_payload(secret, ts, body)
        upper_sig = "sha256=" + sig.split("=", 1)[1].upper()

        with patch("app.engine.webhook_sig.hmac.compare_digest", wraps=hmac.compare_digest) as spy:
            ok, err = verify_webhook_hmac(secret, body, upper_sig, f"  {ts}  ", now_ts=ts)

        assert ok is True
        assert err is None
        assert spy.call_count == 1

    def test_uses_current_time_when_now_ts_omitted(self) -> None:
        secret = "whsec_live_clock_key"
        ts = int(time.time())
        body = b'{"ping":1}'
        sig = sign_webhook_payload(secret, ts, body)

        ok, err = verify_webhook_hmac(secret, body, sig, str(ts))
        assert ok is True
        assert err is None

    def test_rejects_tampered_body_or_wrong_secret_or_signed_ts_mismatch(self) -> None:
        secret = "whsec_inbound_secret_key"
        ts = 1_700_000_500
        body = b'{"amount":"100"}'
        sig = sign_webhook_payload(secret, ts, body)

        ok_body, err_body = verify_webhook_hmac(secret, b'{"amount":"999"}', sig, str(ts), now_ts=ts)
        assert ok_body is False
        assert err_body is not None

        ok_sec, err_sec = verify_webhook_hmac("whsec_wrong_secret", body, sig, str(ts), now_ts=ts)
        assert ok_sec is False
        assert err_sec is not None

        ok_ts, err_ts = verify_webhook_hmac(secret, body, sig, str(ts + 1), now_ts=ts + 1)
        assert ok_ts is False
        assert err_ts is not None

    def test_rejects_replay_outside_tolerance(self) -> None:
        secret = "whsec_inbound_secret_key"
        ts = 1_700_000_500
        body = b'{"event":"test"}'
        sig = sign_webhook_payload(secret, ts, body)

        ok_old, err_old = verify_webhook_hmac(secret, body, sig, str(ts), now_ts=ts + 301)
        assert ok_old is False
        assert err_old is not None

        ok_future, err_future = verify_webhook_hmac(secret, body, sig, str(ts), now_ts=ts - 301)
        assert ok_future is False
        assert err_future is not None

        ok_custom, _ = verify_webhook_hmac(secret, body, sig, str(ts), now_ts=ts + 61, tolerance_sec=60)
        assert ok_custom is False

        with pytest.raises(ValueError):
            verify_webhook_hmac(secret, body, sig, str(ts), now_ts=ts, tolerance_sec=-1)

    @pytest.mark.parametrize(
        "bad_sig",
        [
            None,
            "",
            "   ",
            "abcd1234",
            "sha1=" + "a" * 64,
            "sha256=",
            "sha256=abcd",
            "sha256=" + "g" * 64,
            "sha256=  " + "a" * 62,
            "sha256=tiếng_việt_" + "a" * 53,
        ],
    )
    def test_rejects_missing_or_malformed_signature_header(self, bad_sig: str | None) -> None:
        ts = 1_700_000_500
        ok, err = verify_webhook_hmac("whsec_inbound_secret_key", b"{}", bad_sig, str(ts), now_ts=ts)
        assert ok is False
        assert err is not None

    @pytest.mark.parametrize(
        "bad_ts",
        [
            None,
            "",
            "   ",
            "not-a-timestamp",
            "-1700000500",
            "0",
            "1700_000_500",
            "1700000500.0",
            "١٧٠٠٠٠٠٥٠٠",
        ],
    )
    def test_rejects_missing_or_malformed_timestamp_header(self, bad_ts: str | None) -> None:
        secret = "whsec_inbound_secret_key"
        sig = sign_webhook_payload(secret, 1_700_000_500, b"{}")
        ok, err = verify_webhook_hmac(secret, b"{}", sig, bad_ts, now_ts=1_700_000_500)
        assert ok is False
        assert err is not None

    def test_rejects_empty_secret(self) -> None:
        ok, err = verify_webhook_hmac("", b"{}", "sha256=" + "0" * 64, "1700000500", now_ts=1_700_000_500)
        assert ok is False
        assert err is not None


class TestVerifyBearerToken:
    def test_valid_bearer_token_and_uses_compare_digest(self) -> None:
        token = "rh_tok_9876543210abcdef"
        with patch("app.engine.webhook_sig.hmac.compare_digest", wraps=hmac.compare_digest) as spy:
            assert verify_bearer_token(token, f"Bearer {token}") is True
            assert verify_bearer_token(token, f"  bearer   {token}  ") is True
            assert verify_bearer_token(token, f"BEARER {token}") is True
        assert spy.call_count == 3

    @pytest.mark.parametrize(
        "auth_header",
        [
            None,
            "",
            "   ",
            "Bearer",
            "Bearer   ",
            "rh_tok_9876543210abcdef",
            "Basic rh_tok_9876543210abcdef",
            "Bearer wrong_token",
            "Bearer rh_tok_9876543210abcdef extra",
            "Bearer khóa_tiếng_việt",
        ],
    )
    def test_rejects_invalid_bearer_headers(self, auth_header: str | None) -> None:
        assert verify_bearer_token("rh_tok_9876543210abcdef", auth_header) is False

    def test_rejects_empty_expected_token(self) -> None:
        assert verify_bearer_token("", "Bearer anything") is False
        assert verify_bearer_token("   ", "Bearer anything") is False


class TestRedactWebhookHeaders:
    def test_masks_sensitive_headers_and_preserves_safe_headers(self) -> None:
        raw_headers = {
            "Content-Type": "application/json",
            "User-Agent": "PartnerWebhook/1.0",
            "X-Webhook-Timestamp": "1700000500",
            "X-Request-Id": "req-abc-123",
            "Authorization": "Bearer super_secret_val",
            "cookie": "session=xyz123",
            "Set-Cookie": "sid=xyz123; HttpOnly",
            "X-Api-Key": "ak_live_999",
            "X-Webhook-Signature": "sha256=" + "f" * 64,
            "X-Partner-Secret": "s3cr3t",
            "X-Refresh-Token": "tok_abc",
            "Custom-Access-Key": "key_123",
        }
        snapshot = dict(raw_headers)
        redacted = redact_webhook_headers(raw_headers)

        # Input mapping is not mutated
        assert raw_headers == snapshot

        # Safe headers untouched
        assert redacted["Content-Type"] == "application/json"
        assert redacted["User-Agent"] == "PartnerWebhook/1.0"
        assert redacted["X-Webhook-Timestamp"] == "1700000500"
        assert redacted["X-Request-Id"] == "req-abc-123"

        # Sensitive headers masked
        for sensitive_key in (
            "Authorization",
            "cookie",
            "Set-Cookie",
            "X-Api-Key",
            "X-Webhook-Signature",
            "X-Partner-Secret",
            "X-Refresh-Token",
            "Custom-Access-Key",
        ):
            assert redacted[sensitive_key] == REDACTED_HEADER_VALUE
            assert redacted[sensitive_key] == "***"


class TestComputeOutboxBackoffSeconds:
    def test_deterministic_backoff_schedule_and_cap(self) -> None:
        assert OUTBOX_BACKOFF_SCHEDULE_SEC == (30, 120, 600, 3600, 14400)
        assert [compute_outbox_backoff_seconds(i) for i in range(1, 6)] == [30, 120, 600, 3600, 14400]
        assert compute_outbox_backoff_seconds(6) == 14400
        assert compute_outbox_backoff_seconds(20) == 14400

    @pytest.mark.parametrize("bad_attempt", [0, -1, -99, True, False])
    def test_rejects_invalid_attempt(self, bad_attempt: int) -> None:
        with pytest.raises(ValueError):
            compute_outbox_backoff_seconds(bad_attempt)


class TestWebhookSchemas:
    def test_inbound_endpoint_create_valid_and_defaults(self) -> None:
        dto = WebhookEndpointCreateDTO(
            code="DTP_INVOICES_01",
            name="  Luồng hóa đơn DTP  ",
            flow_id=12,
        )
        assert dto.code == "DTP_INVOICES_01"
        assert dto.name == "Luồng hóa đơn DTP"
        assert dto.flow_id == 12
        assert dto.auth_mode == "HMAC_SHA256"
        assert dto.signature_header == "X-Webhook-Signature"
        assert dto.timestamp_header == "X-Webhook-Timestamp"
        assert dto.max_payload_bytes == 5 * 1024 * 1024
        assert dto.is_active is True
        assert dto.secret is None

        dto_bearer = WebhookEndpointCreateDTO(
            code="ERP-WEBHOOK-02",
            name="ERP Bearer",
            flow_id=5,
            auth_mode="BEARER_TOKEN",
            secret="bearer_secret_12345",
        )
        assert dto_bearer.code == "ERP-WEBHOOK-02"
        assert dto_bearer.auth_mode == "BEARER_TOKEN"
        assert dto_bearer.secret == "bearer_secret_12345"

    @pytest.mark.parametrize(
        "bad_code",
        [
            "",
            "A",
            "lowercase_code",
            "1STARTS_WITH_DIGIT",
            "_LEADING_UNDERSCORE",
            "HAS SPACE",
            "DROP TABLE;",
            "A" * 45,
        ],
    )
    def test_inbound_endpoint_rejects_invalid_code(self, bad_code: str) -> None:
        with pytest.raises(ValidationError):
            WebhookEndpointCreateDTO(code=bad_code, name="Test", flow_id=1)

    def test_inbound_endpoint_rejects_bad_auth_mode_headers_or_weak_secret(self) -> None:
        with pytest.raises(ValidationError):
            WebhookEndpointCreateDTO(
                code="VALID_CODE",
                name="Test",
                flow_id=1,
                auth_mode="BASIC",  # type: ignore[arg-type]
            )

        with pytest.raises(ValidationError):
            WebhookEndpointCreateDTO(
                code="VALID_CODE",
                name="Test",
                flow_id=1,
                signature_header="X-Bad\r\nHeader: 1",
            )

        with pytest.raises(ValidationError):
            WebhookEndpointCreateDTO(
                code="VALID_CODE",
                name="Test",
                flow_id=1,
                secret="short",
            )

        with pytest.raises(ValidationError):
            WebhookEndpointCreateDTO(code="VALID_CODE", name="   ", flow_id=1)

    def test_inbound_endpoint_update_partial_and_response_hides_secret(self) -> None:
        upd = WebhookEndpointUpdateDTO(auth_mode="BEARER_TOKEN", secret="", is_active=False)
        assert upd.auth_mode == "BEARER_TOKEN"
        assert upd.secret is None
        assert upd.is_active is False
        assert upd.name is None

        assert "secret" not in WebhookEndpointResponse.model_fields
        assert "secret_enc" not in WebhookEndpointResponse.model_fields
        assert "has_secret" in WebhookEndpointResponse.model_fields

    def test_outbound_subscription_create_valid_all_events_and_dedup(self) -> None:
        assert set(WEBHOOK_EVENT_TYPES) == {
            "RECON_RUN_COMPLETED",
            "RECON_MISMATCH_DETECTED",
            "BATCH_RUN_COMPLETED",
            "INGEST_COMPLETED",
            "INGEST_FAILED",
            "REPORT_EXPORT_READY",
            "REPORT_EXPORT_FAILED",
        }
        dto = WebhookSubscriptionCreateDTO(
            code="CORE_ALERTS_01",
            name="Cảnh báo đối soát",
            target_url="https://hooks.partner.vn/recon/events",
            events=[
                "RECON_RUN_COMPLETED",
                "RECON_MISMATCH_DETECTED",
                "RECON_RUN_COMPLETED",
                "INGEST_COMPLETED",
                "INGEST_FAILED",
                "REPORT_EXPORT_READY",
            ],
            event_filter=WebhookEventFilter(template_id=3, dataset_id=7),
        )
        assert dto.events == [
            "RECON_RUN_COMPLETED",
            "RECON_MISMATCH_DETECTED",
            "INGEST_COMPLETED",
            "INGEST_FAILED",
            "REPORT_EXPORT_READY",
        ]
        assert dto.timeout_sec == 10
        assert dto.max_retries == 5
        assert dto.allow_private_net is False
        assert dto.is_active is True
        assert dto.event_filter is not None
        assert dto.event_filter.template_id == 3

    @pytest.mark.parametrize(
        "bad_url",
        [
            "",
            "   ",
            "not-a-url",
            "ftp://files.partner.vn/hook",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "https://",
            "https://user:pass@hooks.partner.vn/hook",
            "https://hooks.partner.vn/hook with space",
        ],
    )
    def test_outbound_subscription_rejects_invalid_target_url(self, bad_url: str) -> None:
        with pytest.raises(ValidationError):
            WebhookSubscriptionCreateDTO(
                code="SUB_URL_TEST",
                name="Test URL",
                target_url=bad_url,
                events=["INGEST_COMPLETED"],
            )

    def test_outbound_subscription_rejects_empty_or_unknown_events(self) -> None:
        with pytest.raises(ValidationError):
            WebhookSubscriptionCreateDTO(
                code="SUB_EMPTY_EVT",
                name="Empty events",
                target_url="https://hooks.partner.vn/cb",
                events=[],
            )

        with pytest.raises(ValidationError):
            WebhookSubscriptionCreateDTO(
                code="SUB_BAD_EVT",
                name="Unknown event",
                target_url="https://hooks.partner.vn/cb",
                events=["UNKNOWN_EVENT"],  # type: ignore[list-item]
            )

    def test_outbound_subscription_update_and_response_hides_secret(self) -> None:
        upd = WebhookSubscriptionUpdateDTO(
            target_url="https://hooks.partner.vn/v2",
            events=["INGEST_FAILED", "INGEST_FAILED"],
            timeout_sec=15,
            max_retries=3,
        )
        assert upd.events == ["INGEST_FAILED"]
        assert upd.timeout_sec == 15
        assert upd.max_retries == 3

        with pytest.raises(ValidationError):
            WebhookSubscriptionUpdateDTO(events=[])

        assert "secret" not in WebhookSubscriptionResponse.model_fields
        assert "secret_enc" not in WebhookSubscriptionResponse.model_fields
        assert "has_secret" in WebhookSubscriptionResponse.model_fields
