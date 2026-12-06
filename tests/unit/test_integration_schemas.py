"""Unit tests for Task 121 schemas: API Connector & Integration Flow DTOs (app/schemas/integration.py)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.schemas.dataset import DedupPolicy, WriteMode
from app.schemas.integration import (
    ApiAuthSecretConfig,
    ApiAuthType,
    ApiConnectorCreateDTO,
    ApiConnectorResponse,
    ApiConnectorUpdateDTO,
    FieldMappingItemDTO,
    FlowSourceType,
    IntegrationFlowCreateDTO,
    IntegrationFlowResponse,
    IntegrationFlowUpdateDTO,
    PaginationMode,
    PostActionConfigDTO,
    PostActionType,
    RangeMode,
    RestApiSourceConfigDTO,
)


class TestApiConnectorSchemas:
    def test_auth_none_connector_valid_and_response_hides_secrets(self) -> None:
        dto = ApiConnectorCreateDTO(
            code="PARTNER_PUBLIC_API",
            name="  Partner Public API  ",
            base_url="https://api.partner.vn/v1",
            auth_type="NONE",
            default_headers={"Accept": "application/json", "X-Client-Id": "reconhub"},
            timeout_sec=45,
            verify_ssl=True,
            allow_private_net=False,
        )
        assert dto.code == "PARTNER_PUBLIC_API"
        assert dto.name == "Partner Public API"
        assert dto.auth_type == ApiAuthType.NONE
        assert dto.auth_config is None
        assert dto.timeout_sec == 45

        resp = ApiConnectorResponse(
            id=1,
            code=dto.code,
            name=dto.name,
            base_url=dto.base_url,
            auth_type=dto.auth_type,
            has_auth_secret=False,
            default_headers=dto.default_headers,
            timeout_sec=dto.timeout_sec,
            created_by="admin",
            created_at=datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc),
        )
        dumped = resp.model_dump()
        assert dumped["has_auth_secret"] is False
        assert "auth_config" not in dumped
        assert "auth_config_enc" not in dumped

        # Extra secret fields passed into ApiConnectorResponse must be rejected
        with pytest.raises(ValidationError):
            ApiConnectorResponse(
                id=1,
                code="PARTNER_PUBLIC_API",
                name="Partner",
                base_url="https://api.partner.vn",
                auth_type=ApiAuthType.BEARER,
                has_auth_secret=True,
                created_by="admin",
                created_at=datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc),
                auth_config_enc="gAAAAAB...",  # type: ignore[call-arg]
            )

    def test_auth_secret_configs_for_all_auth_types(self) -> None:
        # 1. API_KEY
        c_key = ApiConnectorCreateDTO(
            code="ERP_API_KEY",
            name="ERP Key",
            base_url="https://erp.example.com",
            auth_type=ApiAuthType.API_KEY,
            auth_config=ApiAuthSecretConfig(header_name="X-Partner-Key", api_key="k_test_123456"),
        )
        assert c_key.auth_config is not None
        assert c_key.auth_config.header_name == "X-Partner-Key"
        assert c_key.auth_config.key_name == "X-Partner-Key"
        assert "k_test_123456" not in repr(c_key.auth_config)

        with pytest.raises(ValidationError):
            ApiConnectorCreateDTO(
                code="ERP_API_KEY",
                name="ERP Key",
                base_url="https://erp.example.com",
                auth_type=ApiAuthType.API_KEY,
                auth_config=ApiAuthSecretConfig(header_name="X-Partner-Key"),
            )

        # 2. BEARER
        c_bearer = ApiConnectorCreateDTO(
            code="CRM_BEARER",
            name="CRM Bearer",
            base_url="https://crm.example.com",
            auth_type="BEARER",
            auth_config=ApiAuthSecretConfig(token="tok_placeholder_123"),
        )
        assert c_bearer.auth_config is not None
        assert c_bearer.auth_config.token == "tok_placeholder_123"
        assert "tok_placeholder_123" not in repr(c_bearer.auth_config)

        with pytest.raises(ValidationError):
            ApiConnectorCreateDTO(
                code="CRM_BEARER",
                name="CRM Bearer",
                base_url="https://crm.example.com",
                auth_type="BEARER",
                auth_config=None,
            )

        # 3. BASIC
        c_basic = ApiConnectorCreateDTO(
            code="CORE_BASIC",
            name="Core Basic",
            base_url="https://core.example.com",
            auth_type="BASIC",
            auth_config=ApiAuthSecretConfig(username="svc_recon", password="pw_placeholder"),
        )
        assert c_basic.auth_config is not None
        assert c_basic.auth_config.username == "svc_recon"

        with pytest.raises(ValidationError):
            ApiConnectorCreateDTO(
                code="CORE_BASIC",
                name="Core Basic",
                base_url="https://core.example.com",
                auth_type="BASIC",
                auth_config=ApiAuthSecretConfig(username="svc_recon"),
            )

        # 4. OAUTH2_CLIENT_CREDENTIALS
        c_oauth = ApiConnectorCreateDTO(
            code="BANK_OAUTH",
            name="Bank OAuth2",
            base_url="https://bank.example.com",
            auth_type="OAUTH2_CLIENT_CREDENTIALS",
            auth_config=ApiAuthSecretConfig(
                token_url="https://auth.bank.example.com/oauth2/token",
                client_id="recon_client",
                client_secret="sec_placeholder",
                scope="settlement.read",
            ),
        )
        assert c_oauth.auth_config is not None
        assert c_oauth.auth_config.scope == "settlement.read"

        with pytest.raises(ValidationError):
            ApiConnectorCreateDTO(
                code="BANK_OAUTH",
                name="Bank OAuth2",
                base_url="https://bank.example.com",
                auth_type="OAUTH2_CLIENT_CREDENTIALS",
                auth_config=ApiAuthSecretConfig(
                    token_url="ftp://auth.bank.example.com/token",
                    client_id="recon_client",
                    client_secret="sec_placeholder",
                ),
            )

    @pytest.mark.parametrize(
        "bad_code",
        ["", "A", "1START_DIGIT", "lower_case", "HAS-DASH", "A" * 42, "DROP TABLE"],
    )
    def test_connector_code_regex_enforced(self, bad_code: str) -> None:
        with pytest.raises(ValidationError):
            ApiConnectorCreateDTO(
                code=bad_code,
                name="Bad Code",
                base_url="https://api.example.com",
            )

    @pytest.mark.parametrize(
        "bad_url",
        [
            "",
            "ftp://api.example.com/v1",
            "file:///etc/passwd",
            "https://user:pass@api.example.com/v1",
            "https://api.example.com\\@evil.com/v1",
            "https:///no-host",
            "https://api.example.com:99999/v1",
        ],
    )
    def test_connector_base_url_validation(self, bad_url: str) -> None:
        with pytest.raises(ValidationError):
            ApiConnectorCreateDTO(
                code="VALID_CODE",
                name="Connector",
                base_url=bad_url,
            )

    @pytest.mark.parametrize("bad_timeout", [0, -5, 121, 500])
    def test_connector_timeout_bounds(self, bad_timeout: int) -> None:
        with pytest.raises(ValidationError):
            ApiConnectorCreateDTO(
                code="VALID_CODE",
                name="Connector",
                base_url="https://api.example.com",
                timeout_sec=bad_timeout,
            )

    @pytest.mark.parametrize(
        "bad_headers",
        [
            {"Authorization": "Bearer leaked"},
            {"X-Api-Key": "leaked"},
            {"Cookie": "sid=123"},
            {"X-Partner-Secret": "leaked"},
            {"Bad Header": "val"},
            {"X-Test": "line1\r\nInjected: evil"},
        ],
    )
    def test_default_headers_block_crlf_and_sensitive_auth_headers(self, bad_headers: dict[str, str]) -> None:
        with pytest.raises(ValidationError):
            ApiConnectorCreateDTO(
                code="VALID_CODE",
                name="Connector",
                base_url="https://api.example.com",
                default_headers=bad_headers,
            )

    def test_connector_update_dto_partial_validation(self) -> None:
        upd = ApiConnectorUpdateDTO(timeout_sec=60, allow_private_net=True, row_version=2)
        assert upd.timeout_sec == 60
        assert upd.allow_private_net is True
        assert upd.expected_row_version == 2


class TestIntegrationFlowSchemas:
    def test_rest_api_source_config_and_cursor_validation(self) -> None:
        src = RestApiSourceConfigDTO(
            endpoint_path="v1/invoices",
            method="post",  # type: ignore[arg-type]
            query_params={"org": "HN"},
            body_template={"from": "{{from_date}}"},
            records_json_path="$.data.items",
            pagination_mode="CURSOR",
            cursor_param="after",
            next_cursor_json_path="$.meta.next_cursor",
            page_size=200,
            max_pages=20,
            max_rows=10_000,
        )
        assert src.endpoint_path == "/v1/invoices"
        assert src.method == "POST"
        assert src.pagination_mode == PaginationMode.CURSOR

        # CURSOR mode without next_cursor_json_path must fail
        with pytest.raises(ValidationError):
            RestApiSourceConfigDTO(
                endpoint_path="/v1/invoices",
                pagination_mode="CURSOR",
            )

        # Protocol-relative or full URL in endpoint_path must fail (anti-host-override)
        with pytest.raises(ValidationError):
            RestApiSourceConfigDTO(endpoint_path="//evil.example.com/steal")
        with pytest.raises(ValidationError):
            RestApiSourceConfigDTO(endpoint_path="https://evil.example.com/steal")

        # Bounds on page_size (1..5000), max_pages (1..100_000), max_rows (1..500_000), max_retries (0..10), concurrency (1..20)
        defaults_src = RestApiSourceConfigDTO()
        assert defaults_src.max_pages == 100_000
        assert defaults_src.max_rows == 500_000
        assert defaults_src.max_retries == 5
        assert defaults_src.concurrency == 5

        with pytest.raises(ValidationError):
            RestApiSourceConfigDTO(page_size=5001)
        with pytest.raises(ValidationError):
            RestApiSourceConfigDTO(max_pages=100_001)
        with pytest.raises(ValidationError):
            RestApiSourceConfigDTO(max_rows=500_001)
        with pytest.raises(ValidationError):
            RestApiSourceConfigDTO(max_retries=11)
        with pytest.raises(ValidationError):
            RestApiSourceConfigDTO(concurrency=21)

        # Custom token_expires_path & token_ttl_sec on ApiAuthSecretConfig
        auth_ttl = ApiAuthSecretConfig(
            login_url="https://api.example.com/auth",
            token_expires_path="$.result.customTtl",
            token_ttl_sec=1800,
        )
        assert auth_ttl.token_expires_path == "$.result.customTtl"
        assert auth_ttl.token_ttl_sec == 1800

        with pytest.raises(ValidationError):
            ApiAuthSecretConfig(token_expires_path="$.bad[idx]")

        # Invalid JSONPath rejected at DTO boundary
        with pytest.raises(ValidationError):
            RestApiSourceConfigDTO(records_json_path="$.results[bad_idx]")

    def test_field_mapping_item_validates_dataset_col_name(self) -> None:
        item = FieldMappingItemDTO(
            source="customer.code",
            target="CUSTOMER_CODE",
            default="UNKNOWN",
            norm=["trim", "upper"],
        )
        assert item.source == "customer.code"
        assert item.target == "CUSTOMER_CODE"

        with pytest.raises(ValidationError):
            FieldMappingItemDTO(source="id", target="__BATCH_ID")
        with pytest.raises(ValidationError):
            FieldMappingItemDTO(source="id", target="bad.col")

    def test_two_flows_same_dataset_different_per_source_write_modes(self) -> None:
        # Intraday API flow -> UPSERT every 15 mins
        flow_intraday = IntegrationFlowCreateDTO(
            code="FLOW_DTP_INTRADAY",
            name="Luồng API trong ngày",
            source_type=FlowSourceType.REST_API,
            api_connector_id=10,
            source_config=RestApiSourceConfigDTO(
                endpoint_path="/v1/txns",
                records_json_path="$.items",
                pagination_mode=PaginationMode.PAGE,
                page_size=500,
            ),
            target_dataset_id=5,
            write_mode=WriteMode.UPSERT,
            dedup_policy=DedupPolicy.LAST_WINS,
            range_mode=RangeMode.PAYLOAD_MIN_MAX,
            field_mapping=[
                FieldMappingItemDTO(source="txn.id", target="TXN_ID"),
                FieldMappingItemDTO(source="amount", target="AMOUNT"),
            ],
            schedule_enabled=True,
            cron_expr="*/15 8-20 * * 1-6",
        )
        assert flow_intraday.write_mode == WriteMode.UPSERT
        assert flow_intraday.cron_expr == "*/15 8-20 * * 1-6"

        # End-of-day settlement flow -> REPLACE_RANGE + trigger Template Run
        flow_eod = IntegrationFlowCreateDTO(
            code="FLOW_DTP_EOD",
            name="Luồng chốt cuối ngày",
            source_type="REST_API",
            api_connector_id=10,
            source_config={"endpoint_path": "/v1/eod", "records_json_path": "$.rows"},
            target_dataset_id=5,
            write_mode="REPLACE_RANGE",
            dedup_policy="REJECT_DUPLICATE",
            range_mode="FLOW_WINDOW",
            field_mapping=[
                FieldMappingItemDTO(source="txn_id", target="TXN_ID"),
                FieldMappingItemDTO(source="amount", target="AMOUNT"),
            ],
            schedule_enabled=True,
            cron_expr="30 23 * * *",
            post_action_type=PostActionType.TRIGGER_TEMPLATE_RUN,
            post_action_config=PostActionConfigDTO(template_id=42, window_days=1),
        )
        assert flow_eod.write_mode == WriteMode.REPLACE_RANGE
        assert flow_eod.dedup_policy == DedupPolicy.REJECT_DUPLICATE
        assert flow_eod.range_mode == RangeMode.FLOW_WINDOW
        assert flow_eod.post_action_type == PostActionType.TRIGGER_TEMPLATE_RUN
        assert flow_eod.post_action_config is not None
        assert flow_eod.post_action_config.template_id == 42

    def test_flow_cross_field_validations(self) -> None:
        # 1. REST_API requires api_connector_id
        with pytest.raises(ValidationError):
            IntegrationFlowCreateDTO(
                code="FLOW_NO_CONN",
                name="Missing Connector",
                source_type="REST_API",
                target_dataset_id=1,
            )

        # 2. WEBHOOK source_type does NOT require api_connector_id
        webhook_flow = IntegrationFlowCreateDTO(
            code="FLOW_WEBHOOK_IN",
            name="Luồng nhận Webhook",
            source_type="WEBHOOK",
            target_dataset_id=1,
            write_mode="APPEND",
        )
        assert webhook_flow.api_connector_id is None

        # 3. schedule_enabled=True requires valid cron_expr
        with pytest.raises(ValidationError):
            IntegrationFlowCreateDTO(
                code="FLOW_BAD_SCHED",
                name="Missing Cron",
                source_type="WEBHOOK",
                target_dataset_id=1,
                schedule_enabled=True,
                cron_expr=None,
            )
        with pytest.raises(ValidationError):
            IntegrationFlowCreateDTO(
                code="FLOW_BAD_CRON",
                name="Invalid Cron",
                source_type="WEBHOOK",
                target_dataset_id=1,
                schedule_enabled=True,
                cron_expr="60 25 * * *",
            )

        # 4. TRIGGER_TEMPLATE_RUN requires template_id; TRIGGER_BATCH_RUN requires batch_def_id
        with pytest.raises(ValidationError):
            IntegrationFlowCreateDTO(
                code="FLOW_BAD_POST_1",
                name="Missing template_id",
                source_type="WEBHOOK",
                target_dataset_id=1,
                post_action_type="TRIGGER_TEMPLATE_RUN",
                post_action_config=PostActionConfigDTO(),
            )
        with pytest.raises(ValidationError):
            IntegrationFlowCreateDTO(
                code="FLOW_BAD_POST_2",
                name="Missing batch_def_id",
                source_type="WEBHOOK",
                target_dataset_id=1,
                post_action_type="TRIGGER_BATCH_RUN",
                post_action_config=PostActionConfigDTO(template_id=5),
            )
        ok_batch = IntegrationFlowCreateDTO(
            code="FLOW_OK_BATCH",
            name="Trigger Batch",
            source_type="WEBHOOK",
            target_dataset_id=1,
            post_action_type="TRIGGER_BATCH_RUN",
            post_action_config=PostActionConfigDTO(batch_def_id=9),
        )
        assert ok_batch.post_action_config is not None
        assert ok_batch.post_action_config.batch_def_id == 9

        # 5. Duplicate target columns in field_mapping rejected
        with pytest.raises(ValidationError):
            IntegrationFlowCreateDTO(
                code="FLOW_DUP_MAP",
                name="Dup Mapping",
                source_type="WEBHOOK",
                target_dataset_id=1,
                field_mapping=[
                    FieldMappingItemDTO(source="a", target="COL_A"),
                    FieldMappingItemDTO(source="b", target="COL_A"),
                ],
            )

    def test_flow_update_and_response_models(self) -> None:
        upd = IntegrationFlowUpdateDTO(
            write_mode="TRUNCATE_LOAD",
            schedule_enabled=True,
            cron_expr="0 6 * * *",
            expected_row_version=3,
        )
        assert upd.write_mode == WriteMode.TRUNCATE_LOAD
        assert upd.cron_expr == "0 6 * * *"
        assert upd.expected_row_version == 3

        with pytest.raises(ValidationError):
            IntegrationFlowUpdateDTO(cron_expr="invalid cron")

        resp = IntegrationFlowResponse(
            id=7,
            code="FLOW_DTP_EOD",
            name="Luồng chốt cuối ngày",
            source_type=FlowSourceType.REST_API,
            api_connector_id=10,
            target_dataset_id=5,
            write_mode=WriteMode.REPLACE_RANGE,
            dedup_policy=DedupPolicy.LAST_WINS,
            range_mode=RangeMode.FLOW_WINDOW,
            schedule_enabled=True,
            cron_expr="30 23 * * *",
            created_by="admin",
            created_at=datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc),
        )
        assert resp.id == 7
        assert resp.write_mode == WriteMode.REPLACE_RANGE
