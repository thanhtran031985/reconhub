"""Unit tests for Task 1015 Step 1: Inbound Data API schema, migration & Pydantic DTOs."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.core.time import utc_now_naive
from app.db.helpers import chunked_values
from app.db.metadata import (
    recon_dataset,
    recon_inbound_api,
    recon_inbound_api_log,
    recon_inbound_api_target,
)
from app.schemas.errors import ErrorCode
from app.schemas.inbound_api import (
    ActionModeConfig,
    AuthType,
    ConditionalRule,
    CrossFieldRule,
    DeletePolicy,
    ExecutionMode,
    FieldValidationRule,
    InboundApiCreate,
    InboundApiTargetIn,
    LookupRule,
    PayloadValidationConfig,
    ReferentialCheckRule,
    WriteAction,
)
from app.services.metadata_migration import CONFIG_ONLY_TABLES, RECON_TABLES_ORDER
from app.services.schema_inspector import TABLE_DESCRIPTIONS, domain_for_table


def _alembic_cfg(db_path: Path) -> Config:
    root = Path(__file__).resolve().parents[2]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    return cfg


def test_migration_0049_upgrade_downgrade_upgrade_and_unique_constraints(tmp_path: Path) -> None:
    db_path = tmp_path / "test_0049.db"
    cfg = _alembic_cfg(db_path)

    # Upgrade to head
    command.upgrade(cfg, "head")

    engine = sa.create_engine(f"sqlite:///{db_path.as_posix()}")
    try:
        insp = sa.inspect(engine)
        tables = {t.upper() for t in insp.get_table_names()}
        assert "RECON_INBOUND_API" in tables
        assert "RECON_INBOUND_API_TARGET" in tables
        assert "RECON_INBOUND_API_LOG" in tables

        # Verify unique (API_ID, IDEMPOTENCY_KEY) on RECON_INBOUND_API_LOG
        now = utc_now_naive()
        with engine.begin() as conn:
            res = conn.execute(
                recon_inbound_api.insert().values(
                    CODE="O2C_ORDER_API",
                    NAME="Order Inbound API",
                    IS_ACTIVE="N",
                    EXECUTION_MODE="SYNC",
                    ALLOWED_METHODS="POST,PUT,DELETE",
                    AUTH_TYPE="OAUTH2_CLIENT_CREDENTIALS",
                    OAUTH_CLIENT_ID="erp_o2c_client",
                    OAUTH_TOKEN_TTL_SEC=3600,
                    DELETE_POLICY="SOFT_DELETE",
                    CREATED_BY="admin",
                    CREATED_AT=now,
                )
            )
            api_id = int(res.inserted_primary_key[0])

            conn.execute(
                recon_inbound_api_log.insert().values(
                    API_ID=api_id,
                    IDEMPOTENCY_KEY="idemp-001",
                    HTTP_METHOD="POST",
                    EXECUTION_MODE="SYNC",
                    STATUS="APPLIED",
                    PAYLOAD_SHA256="a" * 64,
                    PAYLOAD_BYTES=42,
                    RECEIVED_AT=now,
                )
            )

        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    recon_inbound_api_log.insert().values(
                        API_ID=api_id,
                        IDEMPOTENCY_KEY="idemp-001",
                        HTTP_METHOD="POST",
                        EXECUTION_MODE="SYNC",
                        STATUS="APPLIED",
                        PAYLOAD_SHA256="a" * 64,
                        PAYLOAD_BYTES=42,
                        RECEIVED_AT=now,
                    )
                )

        # Verify RECON_INGEST_BATCH accepts SOURCE_TYPE='INBOUND_API' & new WRITE_MODE values
        with engine.begin() as conn:
            ds_res = conn.execute(
                recon_dataset.insert().values(
                    CODE="O2C_ORDER",
                    NAME="Orders",
                    TABLE_NAME="RECON_DS_O2C_ORDER",
                    DEFAULT_WRITE_MODE="UPSERT",
                    CREATED_BY="admin",
                    CREATED_AT=now,
                    UPDATED_BY="admin",
                    UPDATED_AT=now,
                )
            )
            ds_id = int(ds_res.inserted_primary_key[0])
            conn.execute(
                sa.text(
                    "INSERT INTO RECON_INGEST_BATCH "
                    "(DATASET_ID, SOURCE_TYPE, WRITE_MODE, STATUS, CREATED_BY, CREATED_AT) "
                    "VALUES (:ds, 'INBOUND_API', 'ACTION_DRIVEN', 'DONE', 'admin', :ts)"
                ),
                {"ds": ds_id, "ts": now},
            )
            # Also verify Target FK & unique step_order
            conn.execute(
                recon_inbound_api_target.insert().values(
                    API_ID=api_id,
                    STEP_ORDER=1,
                    TARGET_NAME="Order Header",
                    TARGET_DATASET_ID=ds_id,
                    RECORDS_PATH="$",
                    WRITE_ACTION_DEFAULT="UPSERT",
                    FIELD_MAPPING_JSON='{"ORDER_NO": "order_no"}',
                    CREATED_AT=now,
                )
            )
        # Clean up INBOUND_API test row in RECON_INGEST_BATCH before downgrade check
        with engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM RECON_INGEST_BATCH WHERE SOURCE_TYPE = 'INBOUND_API'"))
    finally:
        engine.dispose()
    command.downgrade(cfg, "0048_async_message_relay")
    engine2 = sa.create_engine(f"sqlite:///{db_path.as_posix()}")
    try:
        tables_after_down = {t.upper() for t in sa.inspect(engine2).get_table_names()}
        assert "RECON_INBOUND_API" not in tables_after_down
        assert "RECON_INBOUND_API_TARGET" not in tables_after_down
        assert "RECON_INBOUND_API_LOG" not in tables_after_down
    finally:
        engine2.dispose()

    command.upgrade(cfg, "head")
    engine3 = sa.create_engine(f"sqlite:///{db_path.as_posix()}")
    try:
        tables_after_reup = {t.upper() for t in sa.inspect(engine3).get_table_names()}
        assert {"RECON_INBOUND_API", "RECON_INBOUND_API_TARGET", "RECON_INBOUND_API_LOG"} <= tables_after_reup
    finally:
        engine3.dispose()


def test_metadata_migration_and_schema_inspector_registration() -> None:
    for tbl in ("RECON_INBOUND_API", "RECON_INBOUND_API_TARGET", "RECON_INBOUND_API_LOG"):
        assert tbl in RECON_TABLES_ORDER
        assert tbl in TABLE_DESCRIPTIONS
        assert domain_for_table(tbl)[0] == "recon"
    assert "RECON_INBOUND_API" in CONFIG_ONLY_TABLES
    assert "RECON_INBOUND_API_TARGET" in CONFIG_ONLY_TABLES
    assert "RECON_INBOUND_API_LOG" not in CONFIG_ONLY_TABLES
    # Parent before child
    assert RECON_TABLES_ORDER.index("RECON_DATASET") < RECON_TABLES_ORDER.index("RECON_INBOUND_API_TARGET")
    assert RECON_TABLES_ORDER.index("RECON_INBOUND_API") < RECON_TABLES_ORDER.index("RECON_INBOUND_API_TARGET")
    assert RECON_TABLES_ORDER.index("RECON_INBOUND_API") < RECON_TABLES_ORDER.index("RECON_INBOUND_API_LOG")
    assert RECON_TABLES_ORDER.index("RECON_INGEST_BATCH") < RECON_TABLES_ORDER.index("RECON_INBOUND_API_LOG")
    # No duplicate table names in migration orders (#2)
    assert len(RECON_TABLES_ORDER) == len(set(RECON_TABLES_ORDER))
    assert len(CONFIG_ONLY_TABLES) == len(set(CONFIG_ONLY_TABLES))


def test_oauth2_jwt_security_and_update_dto_guards() -> None:
    import jwt

    from app.engine.webhook_sig import (
        issue_oauth2_access_token,
        secret_fingerprint,
        verify_oauth2_access_token,
    )
    from app.schemas.inbound_api import InboundApiUpdate

    # Keyed HMAC sfp differs across signing keys (#8)
    assert secret_fingerprint("shortsec", "key-A") != secret_fingerprint("shortsec", "key-B")

    # Issue and verify valid token
    now_ts = 1_700_000_000
    tok, ttl = issue_oauth2_access_token(
        signing_key="master-secret",
        api_code="O2C_ORDER_API",
        client_id="erp_client",
        client_secret="sec-12345678",
        ttl_seconds=300,
        scope="o2c:write",
        now_ts=now_ts,
    )
    assert ttl == 300
    ok, err, claims = verify_oauth2_access_token(
        signing_key="master-secret",
        auth_header=f"Bearer {tok}",
        expected_api_code="O2C_ORDER_API",
        expected_client_id="erp_client",
        expected_client_secret="sec-12345678",
        required_scope="o2c:write",
        now_ts=now_ts + 10,
    )
    assert ok and err is None and claims is not None

    # Expired token rejected (#14a)
    ok_exp, _, _ = verify_oauth2_access_token(
        signing_key="master-secret",
        auth_header=f"Bearer {tok}",
        expected_api_code="O2C_ORDER_API",
        expected_client_id="erp_client",
        expected_client_secret="sec-12345678",
        now_ts=now_ts + 301,
    )
    assert not ok_exp

    # Cross-API audience mismatch rejected (#14a)
    ok_aud, _, _ = verify_oauth2_access_token(
        signing_key="master-secret",
        auth_header=f"Bearer {tok}",
        expected_api_code="OTHER_API",
        expected_client_id="erp_client",
        expected_client_secret="sec-12345678",
        now_ts=now_ts + 10,
    )
    assert not ok_aud

    # alg=none / unsigned token rejected (#14a)
    none_tok = jwt.encode(
        {
            "iss": "reconhub-ingest-oauth2",
            "sub": "erp_client",
            "aud": "inbound-api:O2C_ORDER_API",
            "api_code": "O2C_ORDER_API",
            "client_id": "erp_client",
            "sfp": secret_fingerprint("sec-12345678", "master-secret"),
            "iat": now_ts,
            "exp": now_ts + 300,
        },
        "",
        algorithm="none",
    )
    ok_none, _, _ = verify_oauth2_access_token(
        signing_key="master-secret",
        auth_header=f"Bearer {none_tok}",
        expected_api_code="O2C_ORDER_API",
        expected_client_id="erp_client",
        expected_client_secret="sec-12345678",
        now_ts=now_ts + 10,
    )
    assert not ok_none

    # Tampered signature rejected (#14a)
    tampered = tok[:-4] + ("AAAA" if not tok.endswith("AAAA") else "BBBB")
    ok_tamp, _, _ = verify_oauth2_access_token(
        signing_key="master-secret",
        auth_header=f"Bearer {tampered}",
        expected_api_code="O2C_ORDER_API",
        expected_client_id="erp_client",
        expected_client_secret="sec-12345678",
        now_ts=now_ts + 10,
    )
    assert not ok_tamp

    # InboundApiUpdate rejects invalid oauth_client_id (#12)
    with pytest.raises(ValidationError):
        InboundApiUpdate(oauth_client_id="bad id!")
    with pytest.raises(ValidationError):
        InboundApiUpdate(oauth_client_id="x")


def test_error_codes_and_chunked_values() -> None:
    assert ErrorCode.INGEST_API_NOT_FOUND == "INGEST_API_NOT_FOUND"
    assert ErrorCode.INGEST_API_ACTIVE_LOCKED == "INGEST_API_ACTIVE_LOCKED"
    assert ErrorCode.INGEST_API_VALIDATION_FAILED == "INGEST_API_VALIDATION_FAILED"
    assert ErrorCode.INGEST_API_AUTH_INVALID == "INGEST_API_AUTH_INVALID"
    assert ErrorCode.INGEST_API_BUSINESS_KEY_REQUIRED == "INGEST_API_BUSINESS_KEY_REQUIRED"

    chunks = list(chunked_values(["B", "A", "B", "C", "D"], size=2))
    assert chunks == [["B", "A"], ["C", "D"]]


def test_inbound_api_dto_validation_guards() -> None:
    # Valid OAuth2 API DTO
    api = InboundApiCreate(
        code="O2C_ORDER_API",
        name="Order API",
        execution_mode=ExecutionMode.SYNC,
        auth_type=AuthType.OAUTH2_CLIENT_CREDENTIALS,
        oauth_client_id="erp_client_01",
        oauth_token_ttl_sec=1800,
        delete_policy=DeletePolicy.SOFT_DELETE,
        action_mode_config=ActionModeConfig(mode="PAYLOAD_FIELD", action_field="action"),
    )
    assert api.code == "O2C_ORDER_API"
    assert api.auth_type == AuthType.OAUTH2_CLIENT_CREDENTIALS

    # OAuth2 without client_id rejected
    with pytest.raises(ValidationError):
        InboundApiCreate(
            code="O2C_BAD_OAUTH",
            name="Bad OAuth",
            auth_type=AuthType.OAUTH2_CLIENT_CREDENTIALS,
            oauth_client_id="",
        )

    # UPDATE / DELETE / UPSERT target without business_key_cols rejected
    for action in (WriteAction.UPDATE, WriteAction.DELETE, WriteAction.UPSERT):
        with pytest.raises(ValidationError):
            InboundApiTargetIn(
                step_order=1,
                target_name="Order",
                target_dataset_id=10,
                records_path="$",
                write_action_default=action,
                business_key_cols=[],
                field_mapping={"ORDER_NO": "order_no"},
            )

    # REPLACE_BY_PARENT_KEY without parent_key_cols rejected
    with pytest.raises(ValidationError):
        InboundApiTargetIn(
            step_order=2,
            target_name="Order Line",
            target_dataset_id=11,
            records_path="$.lines[*]",
            write_action_default=WriteAction.REPLACE_BY_PARENT_KEY,
            parent_key_cols=[],
            field_mapping={"LINE_NO": "line_no"},
        )

    # ReferentialCheckRule rejects table name outside RECON_DS_*
    with pytest.raises(ValidationError):
        ReferentialCheckRule(
            field="order_no",
            dataset_code="RECON_USER",
            key_col="USERNAME",
        )

    # Valid PayloadValidationConfig with all rule types
    cfg = PayloadValidationConfig(
        fields=[
            FieldValidationRule(field="order_no", required=True, data_type="STRING", min_length=3),
            FieldValidationRule(
                field="currency",
                required=True,
                lookup=LookupRule(lookup_type="CURRENCY_CODE"),
            ),
        ],
        cross_field=[
            CrossFieldRule(
                name="due_after_order",
                left="due_date",
                op="gte",
                right="order_date",
                message="Ngày hạn phải lớn hơn hoặc bằng ngày đơn hàng",
            )
        ],
        referential=[
            ReferentialCheckRule(
                field="order_no",
                dataset_code="O2C_ORDER",
                key_col="ORDER_NO",
                exclude_deleted=True,
            )
        ],
    )
    assert len(cfg.fields) == 2
    assert cfg.referential[0].target_table_name == "RECON_DS_O2C_ORDER"


def test_task1017_multi_field_rules_apply_on_actions_and_field_mapping_specs() -> None:
    from app.schemas.inbound_api import (
        AutoKeyKind,
        FieldMappingSpec,
        LookupDeriveConfig,
        MappingSourceType,
        MissingPolicy,
        PostActionConfig,
        WriteOnPolicy,
        parse_field_mapping_spec,
    )

    assert ErrorCode.INGEST_API_CONFLICT == "INGEST_API_CONFLICT"

    # 1. Multiple independent FieldValidationRules on the SAME (records_path, field)
    # with distinct rule_id, name, when, apply_on_actions, and message
    cfg = PayloadValidationConfig(
        fields=[
            FieldValidationRule(
                rule_id="r_ord_req",
                name="Bắt buộc mã đơn",
                field="order_no",
                required=True,
                apply_on_actions=["INSERT", "UPDATE", "DELETE"],
                message="Thiếu mã đơn hàng",
            ),
            FieldValidationRule(
                rule_id="r_ord_fmt",
                name="Định dạng mã đơn",
                field="order_no",
                regex=r"^SO-\d{4,}$",
                apply_on_actions=["INSERT", "UPDATE"],
                when={"field": "channel", "op": "eq", "value": "ERP"},
                message="Mã đơn ERP phải có tiền tố SO-",
            ),
            FieldValidationRule(
                rule_id="r_amt_min",
                field="total_amount",
                data_type="DECIMAL",
                min_value=Decimal("0"),
                apply_on_actions=["INSERT", "UPDATE"],
                message="Tổng tiền không âm",
            ),
        ],
        conditional=[
            ConditionalRule(
                name="cancel_reason_req",
                when={"field": "status", "op": "eq", "value": "CANCELLED"},
                then_required=["cancel_reason"],
                apply_on_actions=["UPDATE"],
            )
        ],
        cross_field=[
            CrossFieldRule(
                name="total_eq_lines",
                left="total_amount",
                op="eq",
                right="sum(lines.qty * lines.unit_price)",
                apply_on_actions=["INSERT", "UPDATE"],
            )
        ],
        referential=[
            ReferentialCheckRule(
                field="customer_code",
                dataset_code="O2C_CUSTOMER",
                key_col="CUST_CODE",
                apply_on_actions=["INSERT", "UPDATE"],
            )
        ],
    )
    assert len(cfg.fields) == 3
    assert cfg.fields[1].apply_on_actions == ["INSERT", "UPDATE"]
    assert cfg.fields[1].when == {"field": "channel", "op": "eq", "value": "ERP"}
    assert cfg.conditional[0].apply_on_actions == ["UPDATE"]
    assert cfg.cross_field[0].apply_on_actions == ["INSERT", "UPDATE"]
    assert cfg.referential[0].apply_on_actions == ["INSERT", "UPDATE"]

    # Invalid when / invalid apply_on_actions rejected fail-closed
    with pytest.raises(ValidationError):
        FieldValidationRule(field="order_no", when={"field": "x", "op": "eval_op", "value": 1})
    with pytest.raises(ValidationError):
        FieldValidationRule(field="order_no", apply_on_actions=["DROP_TABLE"])  # type: ignore[list-item]

    # 2. Backward-compatible & 6-source FieldMappingSpec parsing
    legacy_str = parse_field_mapping_spec("$.order_no")
    assert legacy_str.source == MappingSourceType.PAYLOAD
    assert legacy_str.path == "$.order_no"
    assert legacy_str.write_on == WriteOnPolicy.ALWAYS

    legacy_dict = parse_field_mapping_spec({"path": "$.currency", "default": "VND", "norm": ["trim", "upper"]})
    assert legacy_dict.source == MappingSourceType.PAYLOAD
    assert legacy_dict.default == "VND"
    assert legacy_dict.norm == ["trim", "upper"]

    parent_shorthand = parse_field_mapping_spec("$parent.__ID")
    assert parent_shorthand.source == MappingSourceType.PARENT_REF
    assert parent_shorthand.parent_ref == "$parent.__ID"

    sys_shorthand = parse_field_mapping_spec("$now_vn")
    assert sys_shorthand.source == MappingSourceType.SYSTEM
    assert sys_shorthand.system_var == "$now_vn"

    full_specs = {
        "ORDER_UUID": FieldMappingSpec(
            source=MappingSourceType.AUTO_KEY,
            auto_key_kind=AutoKeyKind.UUIDV7,
            write_on=WriteOnPolicy.INSERT_ONLY,
        ),
        "ORDER_NO": FieldMappingSpec(
            source=MappingSourceType.PAYLOAD,
            path="$.order_no",
            missing_policy=MissingPolicy.KEEP_OLD,
            write_on=WriteOnPolicy.ALWAYS,
        ),
        "SOURCE_SYS": FieldMappingSpec(
            source=MappingSourceType.CONSTANT,
            value="ERP_SAP",
            write_on=WriteOnPolicy.INSERT_ONLY,
        ),
        "CREATED_AT_VN": FieldMappingSpec(
            source=MappingSourceType.SYSTEM,
            system_var="$now_vn",
            write_on=WriteOnPolicy.INSERT_ONLY,
        ),
        "GROSS_AMOUNT": FieldMappingSpec(
            source=MappingSourceType.EXPR,
            expr="round(qty * unit_price, 2)",
            write_on=WriteOnPolicy.ALWAYS,
        ),
        "CURRENCY_LABEL": FieldMappingSpec(
            source=MappingSourceType.LOOKUP_DERIVE,
            lookup_derive=LookupDeriveConfig(
                source_kind="LOOKUP_CODE",
                source_field="$.currency",
                lookup_type="CURRENCY_CODE",
                return_field="LABEL",
            ),
        ),
        "ORDER_ID": FieldMappingSpec(
            source=MappingSourceType.PARENT_REF,
            parent_ref="$parent.__ID",
        ),
    }
    target = InboundApiTargetIn(
        step_order=1,
        target_name="Order Master",
        target_dataset_id=10,
        records_path="$",
        write_action_default=WriteAction.UPSERT,
        business_key_cols=["ORDER_NO"],
        field_mapping={k: v.model_dump(mode="json") for k, v in full_specs.items()},
    )
    assert "ORDER_UUID" in target.field_mapping

    # Fail-closed validation guards on FieldMappingSpec
    with pytest.raises(ValidationError):
        FieldMappingSpec(source=MappingSourceType.SYSTEM, system_var="$os_environ")
    with pytest.raises(ValidationError):
        FieldMappingSpec(source=MappingSourceType.PARENT_REF, parent_ref="$parent.__class__")
    with pytest.raises(ValidationError):
        LookupDeriveConfig(
            source_kind="DATASET",
            source_field="$.user_id",
            dataset_code="RECON_USER",
            key_col="USERNAME",
            return_col="EMAIL",
        )
    with pytest.raises(ValidationError):
        InboundApiTargetIn(
            step_order=1,
            target_name="Bad Target",
            target_dataset_id=10,
            records_path="$",
            write_action_default=WriteAction.INSERT,
            field_mapping={"COL_A": {"source": "SYSTEM", "system_var": "$bad_var"}},
        )

    # 3. PostActionConfig hook_code storage (zero schema change)
    post_cfg = PostActionConfig(
        emit_outbound_event=True,
        pre_write_hook_code="O2C_NORMALIZE_ORDER",
        post_write_hook_code="O2C_AUDIT_HOOK",
        target_hooks={"1": "MASTER_ENRICH"},
    )
    assert post_cfg.pre_write_hook_code == "O2C_NORMALIZE_ORDER"
    assert post_cfg.target_hooks == {"1": "MASTER_ENRICH"}
    with pytest.raises(ValidationError):
        PostActionConfig(pre_write_hook_code="bad hook!")
