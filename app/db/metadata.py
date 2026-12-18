from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.engine.interfaces import Dialect
from sqlalchemy.types import TypeDecorator, TypeEngine

# Naming convention tường minh
naming_convention = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

metadata = MetaData(naming_convention=naming_convention)


class DecimalText(TypeDecorator[Decimal]):
    """Kiểu Decimal lưu chuỗi TEXT trên SQLite và NUMBER(38,4) trên Oracle."""

    impl = String(60)
    cache_ok = True

    def load_dialect_impl(self, dialect: Dialect) -> TypeEngine[Any]:
        if dialect.name == "oracle":
            return dialect.type_descriptor(Numeric(38, 4))
        return dialect.type_descriptor(String(60))

    def process_bind_param(self, value: Any, dialect: Dialect) -> Any:
        if value is None:
            return None
        if not isinstance(value, Decimal):
            value = Decimal(str(value))
        if dialect.name == "oracle":
            return value
        return str(value)

    def process_result_value(self, value: Any, dialect: Dialect) -> Decimal | None:
        if value is None:
            return None
        return Decimal(str(value))


class JsonText(TypeDecorator[Any]):
    """Kiểu JSON lưu TEXT trên SQLite và CLOB trên Oracle, tự parse dict/list."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Dialect) -> str | None:
        if value is None:
            return None
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False, default=str)
        return str(value)

    def process_result_value(self, value: Any, dialect: Dialect) -> Any:
        if value is None:
            return None
        if isinstance(value, (dict, list)):
            return value
        return json.loads(value)


def pk_id_column() -> Column[int]:
    """Cột ID khóa chính tương thích SQLite và Oracle."""
    return Column(
        "ID",
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )


# 1. Người dùng, phân quyền, hệ thống
recon_user = Table(
    "RECON_USER",
    metadata,
    pk_id_column(),
    Column("USERNAME", String(60), nullable=False, unique=True),
    Column("FULL_NAME", String(200), nullable=False),
    Column("EMAIL", String(200), nullable=True),
    Column("PASSWORD_HASH", String(255), nullable=False),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
    Column("MUST_CHANGE_PW", String(1), nullable=False, default="N"),
    Column("FAILED_COUNT", Integer, nullable=False, default=0),
    Column("LOCKED_UNTIL", DateTime, nullable=True),
    Column("SESSION_VERSION", Integer, nullable=False, default=1),
    Column("LAST_LOGIN_AT", DateTime, nullable=True),
    Column("PW_CHANGED_AT", DateTime, nullable=True),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    # Task 94: liên kết Telegram — chat_id sau khi nhắn /start <mã>.
    Column("TELEGRAM_CHAT_ID", String(64), nullable=True),
    Column("TELEGRAM_LINK_CODE", String(32), nullable=True),
    Column("TELEGRAM_LINK_EXPIRES_AT", DateTime, nullable=True),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
)

recon_user_role = Table(
    "RECON_USER_ROLE",
    metadata,
    Column("USER_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_USER.ID"), primary_key=True),
    Column("ROLE_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_ROLE.ID"), primary_key=True),
    Column("ASSIGNED_BY", String(60), nullable=True),
    Column("ASSIGNED_AT", DateTime, nullable=True),
    Column("CREATED_AT", DateTime, nullable=False),
)

# 1b. Menu, vai trò, phân quyền (task 19, spec 11/11a)
recon_menu_group = Table(
    "RECON_MENU_GROUP",
    metadata,
    Column("CODE", String(40), primary_key=True),
    Column("SOURCE_LABEL", String(100), nullable=False),
    Column("SOURCE_ORDER", Integer, nullable=False),
    Column("DISPLAY_LABEL", String(100), nullable=True),
    Column("DISPLAY_ORDER", Integer, nullable=True),
    Column("IS_REMOVED", String(1), nullable=False, default="N"),
    Column("SYNCED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
)

recon_menu = Table(
    "RECON_MENU",
    metadata,
    Column("CODE", String(40), primary_key=True),
    Column("PATH", String(200), nullable=False),
    Column("ICON", String(60), nullable=True),
    Column("SOURCE_LABEL", String(100), nullable=False),
    Column("SOURCE_GROUP", String(40), ForeignKey("RECON_MENU_GROUP.CODE"), nullable=False),
    Column("SOURCE_ORDER", Integer, nullable=False),
    Column("DISPLAY_LABEL", String(100), nullable=True),
    Column("DISPLAY_GROUP", String(40), ForeignKey("RECON_MENU_GROUP.CODE"), nullable=True),
    Column("DISPLAY_ORDER", Integer, nullable=True),
    Column("IS_HIDEABLE", String(1), nullable=False, default="Y"),
    Column("IS_HIDDEN", String(1), nullable=False, default="N"),
    Column("HIDDEN_REASON", String(300), nullable=True),
    Column("HIDDEN_BY", String(60), nullable=True),
    Column("HIDDEN_AT", DateTime, nullable=True),
    Column("IS_NEW", String(1), nullable=False, default="Y"),
    Column("IS_REMOVED", String(1), nullable=False, default="N"),
    Column("SYNCED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    CheckConstraint("IS_HIDDEN = 'N' OR IS_HIDEABLE = 'Y'", name="ck_recon_menu_hideable"),
    CheckConstraint("IS_HIDDEN = 'N' OR HIDDEN_REASON IS NOT NULL", name="ck_recon_menu_hidden_reason"),
)

recon_role = Table(
    "RECON_ROLE",
    metadata,
    Column("ID", BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True),
    Column("CODE", String(30), nullable=False, unique=True),
    Column("NAME", String(100), nullable=False),
    Column("DESCRIPTION", String(300), nullable=True),
    Column("IS_SYSTEM", String(1), nullable=False, default="N"),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
)

recon_role_menu = Table(
    "RECON_ROLE_MENU",
    metadata,
    Column(
        "ROLE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_ROLE.ID", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("MENU_CODE", String(40), ForeignKey("RECON_MENU.CODE"), primary_key=True),
    Column("GRANTED_BY", String(60), nullable=False),
    Column("GRANTED_AT", DateTime, nullable=False),
)

recon_login_log = Table(
    "RECON_LOGIN_LOG",
    metadata,
    pk_id_column(),
    Column("USERNAME", String(60), nullable=False),
    Column("USER_ID", BigInteger().with_variant(Integer, "sqlite"), nullable=True),
    Column("SUCCESS", String(1), nullable=False),
    Column("REASON", String(40), nullable=True),
    Column("IP", String(60), nullable=True),
    Column("CREATED_AT", DateTime, nullable=False),
    Index("ix_recon_login_log_username_created_at", "USERNAME", "CREATED_AT"),
)

recon_password_reset_token = Table(
    "RECON_PASSWORD_RESET_TOKEN",
    metadata,
    pk_id_column(),
    Column("USER_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_USER.ID"), nullable=False),
    Column("TOKEN_HASH", String(64), nullable=False),
    Column("EXPIRES_AT", DateTime, nullable=False),
    Column("IS_USED", String(1), nullable=False, default="N"),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("CREATED_IP", String(60), nullable=True),
    Index("ix_recon_pwd_reset_token_hash", "TOKEN_HASH"),
    Index("ix_recon_pwd_reset_user_expires", "USER_ID", "EXPIRES_AT"),
)

recon_sso_provider = Table(
    "RECON_SSO_PROVIDER",
    metadata,
    pk_id_column(),
    Column("CODE", String(40), nullable=False),
    Column("NAME", String(120), nullable=False),
    Column("PROVIDER_TYPE", String(20), nullable=False, default="OIDC"),
    Column("ICON", String(60), nullable=True),
    Column("DISCOVERY_URL", String(500), nullable=True),
    Column("ISSUER", String(500), nullable=True),
    Column("AUTH_URL", String(500), nullable=True),
    Column("TOKEN_URL", String(500), nullable=True),
    Column("USERINFO_URL", String(500), nullable=True),
    Column("JWKS_URI", String(500), nullable=True),
    Column("CLIENT_ID", String(255), nullable=True),
    Column("CLIENT_SECRET_ENC", String(1000), nullable=True),
    Column("SCOPES", String(300), nullable=False, default="openid profile email"),
    Column("ALLOWED_DOMAINS", String(500), nullable=True),
    Column("JIT_ENABLED", String(1), nullable=False, default="Y"),
    Column("AUTO_LINK_EMAIL", String(1), nullable=False, default="Y"),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
    Column("SORT_ORDER", Integer, nullable=False, default=10),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    UniqueConstraint("CODE", name="uq_recon_sso_prov_code"),
    CheckConstraint("PROVIDER_TYPE IN ('INTERNAL', 'OIDC')", name="ck_recon_sso_prov_type"),
    CheckConstraint("JIT_ENABLED IN ('Y', 'N')", name="ck_recon_sso_prov_jit"),
    CheckConstraint("AUTO_LINK_EMAIL IN ('Y', 'N')", name="ck_recon_sso_prov_autolink"),
    CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_sso_prov_active"),
)

recon_user_identity = Table(
    "RECON_USER_IDENTITY",
    metadata,
    pk_id_column(),
    Column("USER_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_USER.ID"), nullable=False),
    Column("PROVIDER_CODE", String(40), nullable=False),
    Column("SUBJECT", String(255), nullable=False),
    Column("EMAIL_AT_PROVIDER", String(200), nullable=True),
    Column("LAST_LOGIN_AT", DateTime, nullable=True),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    UniqueConstraint("PROVIDER_CODE", "SUBJECT", name="uq_recon_sso_prov_sub"),
    Index("ix_recon_user_id_user", "USER_ID"),
)

recon_audit_log = Table(
    "RECON_AUDIT_LOG",
    metadata,
    pk_id_column(),
    Column("ENTITY", String(40), nullable=False),
    Column("ENTITY_ID", String(60), nullable=False),
    Column("ACTION", String(40), nullable=False),
    Column("OLD_JSON", JsonText, nullable=True),
    Column("NEW_JSON", JsonText, nullable=True),
    Column("ACTOR", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Index("ix_recon_audit_log_entity_id_created_at", "ENTITY", "ENTITY_ID", "CREATED_AT"),
)

recon_app_setting = Table(
    "RECON_APP_SETTING",
    metadata,
    Column("KEY", String(60), primary_key=True),
    Column("VALUE", String(400), nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
)

# 1c. Thông báo trong app (task 78): chuông + danh sách lưu DB.
recon_notification = Table(
    "RECON_NOTIFICATION",
    metadata,
    pk_id_column(),
    Column("USER_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_USER.ID"), nullable=False),
    Column("TYPE", String(40), nullable=False),
    Column("TITLE", String(200), nullable=False),
    Column("MESSAGE", String(1000), nullable=True),
    Column("LINK", String(500), nullable=True),
    Column("IS_READ", String(1), nullable=False, default="N"),
    Column("CREATED_AT", DateTime, nullable=False),
    # Task 79: tham chiếu entity gốc cho panel chi tiết.
    Column("RELATED_TYPE", String(40), nullable=True),
    Column("RELATED_ID", BigInteger().with_variant(Integer, "sqlite"), nullable=True),
    Index("ix_recon_notification_user_read_created", "USER_ID", "IS_READ", "CREATED_AT"),
)

# Cài đặt nhận thông báo theo user (task 78): thiếu dòng = dùng mặc định
# (lỗi BẬT, DONE TẮT — quyết định task 52).
recon_notification_pref = Table(
    "RECON_NOTIFICATION_PREF",
    metadata,
    Column("USER_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_USER.ID"), primary_key=True),
    Column("EVENT_TYPE", String(40), primary_key=True),
    Column("ENABLED", String(1), nullable=False, default="Y"),
    Column("UPDATED_AT", DateTime, nullable=False),
)

# 2. Data Source
recon_data_source = Table(
    "RECON_DATA_SOURCE",
    metadata,
    pk_id_column(),
    Column("NAME", String(60), nullable=False),
    Column("ENV", String(10), nullable=False),
    Column("PURPOSE", String(10), nullable=False),
    Column("DB_TYPE", String(10), nullable=False),
    Column("HOST", String(200), nullable=True),
    Column("PORT", Integer, nullable=True),
    Column("SERVICE_NAME", String(100), nullable=True),
    Column("FILE_PATH", String(400), nullable=True),
    Column("USERNAME", String(60), nullable=True),
    Column("PASSWORD_ENC", String(1000), nullable=True),
    Column("DEFAULT_SCHEMA", String(60), nullable=True),
    Column("CALL_TIMEOUT_S", Integer, nullable=False, default=600),
    Column("MAX_ROWS", Integer, nullable=False, default=1000000),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
    Column("IS_CURRENT_METADATA", String(1), nullable=False, default="N"),
    Column("LAST_TEST_AT", DateTime, nullable=True),
    Column("LAST_TEST_OK", String(1), nullable=True),
    Column("LAST_TEST_MSG", String(400), nullable=True),
    Column("LAST_TEST_MS", Integer, nullable=True),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("EXT_ATTRS", Text, nullable=True),
    UniqueConstraint("NAME", "ENV", name="uq_recon_data_source_name_env"),
)

# 3. Template
recon_template = Table(
    "RECON_TEMPLATE",
    metadata,
    pk_id_column(),
    Column("CODE", String(60), nullable=False, unique=True),
    Column("NAME", String(200), nullable=False),
    Column("DESCRIPTION", String(1000), nullable=True),
    Column("OWNER", String(60), nullable=False),
    Column("STATUS", String(10), nullable=False, default="DRAFT"),
    Column("CURRENT_VERSION", Integer, nullable=True),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    Column("EXT_ATTRS", Text, nullable=True),
)

recon_template_version = Table(
    "RECON_TEMPLATE_VERSION",
    metadata,
    Column(
        "TEMPLATE_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_TEMPLATE.ID"), primary_key=True
    ),
    Column("VERSION", Integer, primary_key=True),
    Column("STATUS", String(10), nullable=False, default="DRAFT"),
    Column("CONFIG_JSON", JsonText, nullable=False),
    Column(
        "DATA_SOURCE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_DATA_SOURCE.ID"),
        nullable=True,
    ),
    Column("SAMPLE_FILE_ID", BigInteger().with_variant(Integer, "sqlite"), nullable=True),
    Column("DRY_RUN_OK", String(1), nullable=True),
    Column("DRY_RUN_JSON", JsonText, nullable=True),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("ACTIVATED_AT", DateTime, nullable=True),
)

# 4. File, dữ liệu Excel tạm, Run
recon_file = Table(
    "RECON_FILE",
    metadata,
    pk_id_column(),
    Column("SHA256", String(64), nullable=False),
    Column("ORIGINAL_NAME", String(400), nullable=False),
    Column("SIZE_BYTES", BigInteger, nullable=False),
    Column("STORAGE_PATH", String(400), nullable=True),
    Column("SHEETS_JSON", JsonText, nullable=True),
    Column("UPLOADED_BY", String(60), nullable=False),
    Column("UPLOADED_AT", DateTime, nullable=False),
    Column("PURGED_AT", DateTime, nullable=True),
    Index("ix_recon_file_sha256", "SHA256"),
)

recon_excel_load = Table(
    "RECON_EXCEL_LOAD",
    metadata,
    pk_id_column(),
    Column("FILE_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_FILE.ID"), nullable=False),
    Column("SHEET_NAME", String(200), nullable=False),
    Column("TEMPLATE_ID", BigInteger().with_variant(Integer, "sqlite"), nullable=False),
    Column("TEMPLATE_VERSION", Integer, nullable=False),
    Column("ROWS_READ", Integer, nullable=False),
    Column("ROWS_INVALID", Integer, nullable=False, default=0),
    Column("BYTES_EST", BigInteger, nullable=False, default=0),
    Column("CONTROL_TOTAL_FILE", DecimalText, nullable=True),
    Column("CONTROL_TOTAL_CALC", DecimalText, nullable=True),
    Column("LOADED_AT", DateTime, nullable=False),
    Column("PURGED_AT", DateTime, nullable=True),
    # Task 18 (spec 10a §6): UQ đổi sang FILE_SET_HASH; FILE_ID giữ lại
    # = file đầu tiên. 1 file: FILE_SET_HASH = sha256(SHA256 của file).
    Column("FILE_SET_HASH", String(64), nullable=False),
    Column("SOURCE_FILES_JSON", JsonText, nullable=True),
    UniqueConstraint(
        "FILE_SET_HASH",
        "SHEET_NAME",
        "TEMPLATE_ID",
        "TEMPLATE_VERSION",
        name="uq_recon_excel_load_fileset_sheet_tmpl_ver",
    ),
)

recon_excel_row = Table(
    "RECON_EXCEL_ROW",
    metadata,
    Column(
        "LOAD_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_EXCEL_LOAD.ID"), primary_key=True
    ),
    Column(
        "SOURCE_FILE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_FILE.ID"),
        primary_key=True,
    ),
    Column("EXCEL_ROW_NO", Integer, primary_key=True),
    Column("DATA_JSON", JsonText, nullable=False),
    Column("IS_VALID", String(1), nullable=False, default="Y"),
)

recon_run = Table(
    "RECON_RUN",
    metadata,
    pk_id_column(),
    Column("TEMPLATE_ID", BigInteger().with_variant(Integer, "sqlite"), nullable=False),
    Column("TEMPLATE_VERSION", Integer, nullable=False),
    Column("PROFILE_CODE", String(60), nullable=False),
    Column("PROFILE_OVERRIDE", JsonText, nullable=True),
    Column("FILE_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_FILE.ID"), nullable=True),
    Column(
        "EXCEL_LOAD_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_EXCEL_LOAD.ID"), nullable=True
    ),
    Column("SHEET_NAME", String(200), nullable=True),
    Column(
        "DATA_SOURCE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_DATA_SOURCE.ID"),
        nullable=False,
    ),
    Column("P_FROM", DateTime, nullable=False),
    Column("P_TO", DateTime, nullable=False),
    Column("PARAMS_JSON", JsonText, nullable=True),
    Column("APPLY_RANGE_EXCEL", String(1), nullable=False, default="Y"),
    Column("STATUS", String(10), nullable=False, default="QUEUED"),
    Column("STAGE", String(30), nullable=True),
    Column("PROGRESS_PCT", Integer, nullable=False, default=0),
    Column("ERROR_CODE", String(60), nullable=True),
    Column("ERROR_MSG", String(2000), nullable=True),
    Column("CHECKED_BY", String(60), nullable=True),
    Column("CHECKED_AT", DateTime, nullable=True),
    Column("TEMP_PURGED_AT", DateTime, nullable=True),
    Column("TEMP_PURGED_BY", String(60), nullable=True),
    # Task 18 (spec 10a §6): run con của một lần chạy bộ.
    Column(
        "BATCH_RUN_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_BATCH_RUN.ID"),
        nullable=True,
    ),
    Column(
        "BATCH_RUN_ITEM_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_BATCH_RUN_ITEM.ID"),
        nullable=True,
    ),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("STARTED_AT", DateTime, nullable=True),
    Column("FINISHED_AT", DateTime, nullable=True),
    CheckConstraint("P_FROM <= P_TO", name="ck_recon_run_time_range"),
    Index("ix_recon_run_batch", "BATCH_RUN_ID", "STATUS"),
)

recon_run_queue = Table(
    "RECON_RUN_QUEUE",
    metadata,
    Column("RUN_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_RUN.ID"), primary_key=True),
    Column("STATUS", String(12), nullable=False, default="READY"),
    Column("LOCKED_BY", String(100), nullable=True),
    Column("LOCKED_AT", DateTime, nullable=True),
    Column("HEARTBEAT_AT", DateTime, nullable=True),
    Column("RETRY_COUNT", Integer, nullable=False, default=0),
    Column("ENQUEUED_AT", DateTime, nullable=False),
)


def _audit_columns() -> list[Column[Any]]:
    return [
        Column("CREATED_BY", String(60), nullable=False),
        Column("CREATED_AT", DateTime, nullable=False),
        Column("UPDATED_BY", String(60), nullable=False),
        Column("UPDATED_AT", DateTime, nullable=False),
        Column("ROW_VERSION", Integer, nullable=False, default=1),
    ]


# 4b. Bộ đối soát và chạy theo bộ (task 18, spec 10/10a)
recon_batch_def = Table(
    "RECON_BATCH_DEF",
    metadata,
    pk_id_column(),
    Column("CODE", String(60), nullable=False, unique=True),
    Column("NAME", String(200), nullable=False),
    Column("DESCRIPTION", String(1000), nullable=True),
    Column("STATUS", String(10), nullable=False, default="DRAFT"),
    Column("MAX_PARALLEL_PER_DS", Integer, nullable=False, default=2),
    Column("OWNER_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_USER.ID"), nullable=False),
    *_audit_columns(),
    Column("EXT_ATTRS", Text, nullable=True),
    CheckConstraint("STATUS IN ('DRAFT', 'ACTIVE', 'ARCHIVED')", name="ck_recon_batch_def_status"),
    CheckConstraint("MAX_PARALLEL_PER_DS BETWEEN 1 AND 4", name="ck_recon_batch_def_max_parallel"),
    Index("ix_recon_batch_def_status", "STATUS"),
)

recon_batch_def_item = Table(
    "RECON_BATCH_DEF_ITEM",
    metadata,
    pk_id_column(),
    Column(
        "BATCH_DEF_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_BATCH_DEF.ID"),
        nullable=False,
    ),
    Column(
        "TEMPLATE_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_TEMPLATE.ID"), nullable=False
    ),
    Column("SEQ_NO", Integer, nullable=False),
    Column("PRIORITY", Integer, nullable=False, default=100),
    Column("PROFILE_CODE", String(60), nullable=True),
    Column(
        "DATA_SOURCE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_DATA_SOURCE.ID"),
        nullable=True,
    ),
    Column("FILE_PATTERN", String(400), nullable=False),
    Column("MULTI_FILE", String(1), nullable=False, default="N"),
    Column("IS_REQUIRED", String(1), nullable=False, default="Y"),
    Column("PARAMS_OVERRIDE_JSON", JsonText, nullable=True),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
    *_audit_columns(),
    UniqueConstraint("BATCH_DEF_ID", "TEMPLATE_ID", name="uq_recon_batch_def_item_def_tpl"),
    CheckConstraint("SEQ_NO >= 1", name="ck_recon_batch_def_item_seq_no"),
    Index("ix_recon_batch_def_item_def", "BATCH_DEF_ID", "IS_ACTIVE", "SEQ_NO"),
)

recon_batch_run = Table(
    "RECON_BATCH_RUN",
    metadata,
    pk_id_column(),
    Column(
        "BATCH_DEF_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_BATCH_DEF.ID"),
        nullable=False,
    ),
    Column("NAME", String(200), nullable=False),
    Column("PERIOD", String(7), nullable=False),
    Column("PERIOD_FROM", DateTime, nullable=False),
    Column("PERIOD_TO", DateTime, nullable=False),
    Column("STATUS", String(12), nullable=False, default="DRAFT"),
    Column("INCLUDE_WARN", String(1), nullable=False, default="Y"),
    Column("PROD_CONFIRMED_BY", String(60), nullable=True),
    Column("CNT_ITEMS", Integer, nullable=False, default=0),
    Column("CNT_DONE", Integer, nullable=False, default=0),
    Column("CNT_FAILED", Integer, nullable=False, default=0),
    Column("CNT_SKIPPED", Integer, nullable=False, default=0),
    Column("CNT_NOT_RUN", Integer, nullable=False, default=0),
    Column("ZIP_PATH", String(400), nullable=True),
    Column("ZIP_RUN_SET_HASH", String(64), nullable=True),
    Column("STARTED_AT", DateTime, nullable=True),
    Column("FINISHED_AT", DateTime, nullable=True),
    *_audit_columns(),
    CheckConstraint("STATUS IN ('DRAFT', 'RUNNING', 'DONE', 'PARTIAL', 'CANCELLED')", name="ck_recon_batch_run_status"),
    CheckConstraint("PERIOD_FROM <= PERIOD_TO", name="ck_recon_batch_run_period_range"),
    Index("ix_recon_batch_run_def_period", "BATCH_DEF_ID", "PERIOD", "CREATED_AT"),
    Index("ix_recon_batch_run_status", "STATUS", "CREATED_AT"),
)

recon_batch_run_item = Table(
    "RECON_BATCH_RUN_ITEM",
    metadata,
    pk_id_column(),
    Column(
        "BATCH_RUN_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_BATCH_RUN.ID"),
        nullable=False,
    ),
    Column(
        "BATCH_DEF_ITEM_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_BATCH_DEF_ITEM.ID"),
        nullable=False,
    ),
    Column("TEMPLATE_ID", BigInteger().with_variant(Integer, "sqlite"), nullable=False),
    Column("TEMPLATE_VERSION", Integer, nullable=True),
    Column("PROFILE_CODE", String(60), nullable=False),
    Column(
        "DATA_SOURCE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_DATA_SOURCE.ID"),
        nullable=False,
    ),
    Column("SEQ_NO", Integer, nullable=False),
    Column("PRIORITY", Integer, nullable=False),
    Column("MULTI_FILE", String(1), nullable=False),
    Column("IS_REQUIRED", String(1), nullable=False),
    Column("STATUS", String(12), nullable=False, default="PENDING"),
    Column("SKIP_REASON", String(30), nullable=True),
    Column("SKIPPED_BY", String(60), nullable=True),
    Column("PARAMS_RUN_OVERRIDE_JSON", JsonText, nullable=True),
    Column("PARAMS_RESOLVED_JSON", JsonText, nullable=True),
    Column("PRECHECK_JSON", JsonText, nullable=True),
    Column("PRECHECK_AT", DateTime, nullable=True),
    # KHÔNG khai báo FK (decisions.md 04/11): tránh tham chiếu vòng
    # RECON_RUN <-> RECON_BATCH_RUN_ITEM khi tạo/chép; service đảm bảo
    # CURRENT_RUN_ID luôn trỏ tới run có BATCH_RUN_ITEM_ID = chính item.
    Column("CURRENT_RUN_ID", BigInteger().with_variant(Integer, "sqlite"), nullable=True),
    Column("ATTEMPT_NO", Integer, nullable=False, default=0),
    Column("ERROR_CODE", String(60), nullable=True),
    Column("ERROR_MSG", String(2000), nullable=True),
    *_audit_columns(),
    UniqueConstraint("BATCH_RUN_ID", "BATCH_DEF_ITEM_ID", name="uq_recon_batch_run_item_run_defitem"),
    CheckConstraint(
        "STATUS IN ('PENDING', 'READY', 'WARN', 'ERROR', 'SKIPPED', 'NOT_RUN', 'QUEUED', 'RUNNING', 'DONE', 'FAILED')",
        name="ck_recon_batch_run_item_status",
    ),
    Index("ix_recon_batch_run_item_run", "BATCH_RUN_ID", "STATUS", "SEQ_NO"),
)

recon_batch_run_file = Table(
    "RECON_BATCH_RUN_FILE",
    metadata,
    pk_id_column(),
    Column(
        "BATCH_RUN_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_BATCH_RUN.ID"),
        nullable=False,
    ),
    Column("FILE_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_FILE.ID"), nullable=False),
    Column("ORIGINAL_NAME", String(400), nullable=False),
    Column("NORMALIZED_NAME", String(400), nullable=False),
    Column(
        "FROM_ZIP_FILE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_FILE.ID"),
        nullable=True,
    ),
    Column(
        "BATCH_RUN_ITEM_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_BATCH_RUN_ITEM.ID"),
        nullable=True,
    ),
    Column("MATCH_STATE", String(12), nullable=False, default="UNMATCHED"),
    Column("MATCH_BY", String(10), nullable=True),
    Column("CANDIDATE_ITEM_IDS", JsonText, nullable=True),
    Column("SHEET_NAME", String(200), nullable=True),
    Column("SEQ_IN_ITEM", Integer, nullable=True),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    UniqueConstraint("BATCH_RUN_ID", "ORIGINAL_NAME", name="uq_recon_batch_run_file_run_name"),
    CheckConstraint(
        "MATCH_STATE IN ('MATCHED', 'AMBIGUOUS', 'UNMATCHED', 'IGNORED', 'REPLACED')",
        name="ck_recon_batch_run_file_match_state",
    ),
    CheckConstraint(
        "MATCH_BY IS NULL OR MATCH_BY IN ('PATTERN', 'HEADER', 'MANUAL')",
        name="ck_recon_batch_run_file_match_by",
    ),
    Index("ix_recon_batch_run_file_item", "BATCH_RUN_ITEM_ID", "MATCH_STATE"),
    Index("ix_recon_batch_run_file_hash", "BATCH_RUN_ID", "FILE_ID"),
)

recon_run_summary = Table(
    "RECON_RUN_SUMMARY",
    metadata,
    Column("RUN_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_RUN.ID"), primary_key=True),
    Column("EXCEL_ROWS_READ", Integer, nullable=False, default=0),
    Column("EXCEL_ROWS_OUT_OF_RANGE", Integer, nullable=False, default=0),
    Column("EXCEL_ROWS_INVALID", Integer, nullable=False, default=0),
    Column("EXCEL_GROUPS", Integer, nullable=False, default=0),
    Column("DB_ROWS", Integer, nullable=False, default=0),
    Column("DB_GROUPS", Integer, nullable=False, default=0),
    Column("CNT_MATCHED", Integer, nullable=False, default=0),
    Column("CNT_MISMATCH", Integer, nullable=False, default=0),
    Column("CNT_MISSING_IN_DB", Integer, nullable=False, default=0),
    Column("CNT_MISSING_IN_EXCEL", Integer, nullable=False, default=0),
    Column("CNT_INCONSISTENT", Integer, nullable=False, default=0),
    Column("CNT_DUPLICATE", Integer, nullable=False, default=0),
    Column("CONTROL_TOTAL_FILE", DecimalText, nullable=True),
    Column("CONTROL_TOTAL_CALC", DecimalText, nullable=True),
    Column("CONTROL_TOTAL_OK", String(1), nullable=True),
    Column("MEASURE_TOTALS_JSON", JsonText, nullable=True),
    Column("STATUS_AMOUNTS_JSON", JsonText, nullable=True),
    Column("COLUMNS_JSON", JsonText, nullable=True),
    Column("SOURCE_SQL", Text, nullable=True),
    Column("DURATION_MS", Integer, nullable=False, default=0),
)

# 5. Kết quả
recon_result_row = Table(
    "RECON_RESULT_ROW",
    metadata,
    Column("RUN_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_RUN.ID"), primary_key=True),
    Column("ROW_NO", Integer, primary_key=True),
    Column("KEY_TEXT", String(1000), nullable=False),
    Column("KEY_HASH", String(64), nullable=False),
    Column("STATUS", String(20), nullable=False),
    Column("KEY_JSON", JsonText, nullable=False),
    Column("EXCEL_JSON", JsonText, nullable=True),
    Column("DB_JSON", JsonText, nullable=True),
    Column("DIFF_JSON", JsonText, nullable=True),
    Column("EXCEL_ROW_NOS", Text, nullable=True),
    Column("ABS_DIFF_MAIN", DecimalText, nullable=True),
    Column("ABS_DIFF_SORT", Float, nullable=True),
    Index("ix_recon_result_row_run_status_row", "RUN_ID", "STATUS", "ROW_NO"),
    Index("ix_recon_result_row_run_key_hash", "RUN_ID", "KEY_HASH"),
)

recon_result_diff = Table(
    "RECON_RESULT_DIFF",
    metadata,
    Column("RUN_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_RUN.ID"), primary_key=True),
    Column("ROW_NO", Integer, primary_key=True),
    Column("MEASURE", String(60), primary_key=True),
    Column("EXCEL_VAL", String(400), nullable=True),
    Column("DB_VAL", String(400), nullable=True),
    Column("DIFF_ABS", DecimalText, nullable=True),
    Column("DIFF_PCT", DecimalText, nullable=True),
)

recon_invalid_row = Table(
    "RECON_INVALID_ROW",
    metadata,
    Column("RUN_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_RUN.ID"), primary_key=True),
    Column("EXCEL_ROW_NO", Integer, primary_key=True),
    Column("FIELD", String(60), nullable=True),
    Column("RAW_VALUE", String(1000), nullable=True),
    Column("REASON_CODE", String(40), primary_key=True),
)

# 6. Xử lý chênh lệch [GĐ3]
recon_issue_reason = Table(
    "RECON_ISSUE_REASON",
    metadata,
    Column("CODE", String(40), primary_key=True),
    Column("LABEL", String(200), nullable=False),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
)

recon_issue = Table(
    "RECON_ISSUE",
    metadata,
    pk_id_column(),
    Column("TEMPLATE_ID", BigInteger().with_variant(Integer, "sqlite"), nullable=False),
    Column("PROFILE_CODE", String(60), nullable=False),
    Column("KEY_TEXT", String(1000), nullable=False),
    Column("KEY_HASH", String(64), nullable=False),
    Column("FIRST_RUN_ID", BigInteger().with_variant(Integer, "sqlite"), nullable=False),
    Column("LAST_RUN_ID", BigInteger().with_variant(Integer, "sqlite"), nullable=False),
    Column("STATUS", String(20), nullable=False, default="OPEN"),
    Column("REASON_CODE", String(40), ForeignKey("RECON_ISSUE_REASON.CODE"), nullable=True),
    Column("ASSIGNEE_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_USER.ID"), nullable=True),
    Column("NOTE", String(2000), nullable=True),
    Column("UPDATED_BY", String(60), nullable=True),
    Column("UPDATED_AT", DateTime, nullable=True),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    Column(
        "APPROVAL_INSTANCE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_APPROVAL_INSTANCE.ID", name="fk_recon_issue_app_inst", ondelete="SET NULL"),
        nullable=True,
    ),
    Column("APPROVAL_STATE", String(20), nullable=False, default="NONE", server_default="NONE"),
    UniqueConstraint("TEMPLATE_ID", "PROFILE_CODE", "KEY_HASH", name="uq_recon_issue_tmpl_profile_key"),
    CheckConstraint(
        "APPROVAL_STATE IN ('NONE', 'IN_PROGRESS', 'SENT_BACK', 'APPROVED', 'REJECTED')",
        name="ck_recon_issue_app_state",
    ),
    Index("ix_recon_issue_app_state", "APPROVAL_STATE"),
)

# 7. Lookup Code — Danh mục dùng chung [GĐ3]
recon_lookup_type = Table(
    "RECON_LOOKUP_TYPE",
    metadata,
    Column("LOOKUP_TYPE", String(50), primary_key=True),
    Column("TYPE_NAME", String(200), nullable=False),
    Column("DESCRIPTION", String(500), nullable=True),
    Column("IS_SYSTEM", String(1), nullable=False, default="N"),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
    Column("EXT_ATTRS", Text, nullable=True),
)

recon_lookup_code = Table(
    "RECON_LOOKUP_CODE",
    metadata,
    Column("LOOKUP_TYPE", String(50), ForeignKey("RECON_LOOKUP_TYPE.LOOKUP_TYPE"), primary_key=True),
    Column("LOOKUP_CODE", String(50), primary_key=True),
    Column("MEANING", String(200), nullable=False),
    Column("DESCRIPTION", String(500), nullable=True),
    Column("DISPLAY_ORDER", Integer, nullable=False, default=0),
    Column("COLOR_BADGE", String(30), nullable=True),
    Column("ICON_NAME", String(60), nullable=True),
    Column("IS_DEFAULT", String(1), nullable=False, default="N"),
    Column("IS_SYSTEM", String(1), nullable=False, default="N"),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
    Column("EXT_ATTRS", Text, nullable=True),
)

# 8. Xóa dữ liệu tạm và chuyển metadata
recon_purge_log = Table(
    "RECON_PURGE_LOG",
    metadata,
    pk_id_column(),
    Column("SCOPE", String(20), nullable=False),
    Column("FILTER_JSON", JsonText, nullable=True),
    Column("RUN_COUNT", Integer, nullable=False),
    Column("ROWS_DELETED", Integer, nullable=False),
    Column("BYTES_FREED", BigInteger, nullable=False),
    Column("ACTOR", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
)

recon_metadata_migration = Table(
    "RECON_METADATA_MIGRATION",
    metadata,
    pk_id_column(),
    Column("SOURCE_DS_ID", BigInteger().with_variant(Integer, "sqlite"), nullable=False),
    Column("TARGET_DS_ID", BigInteger().with_variant(Integer, "sqlite"), nullable=False),
    Column("STATUS", String(20), nullable=False, default="QUEUED"),
    Column("MODE", String(20), nullable=False, default="NO_TEMP"),
    Column("STAGE", String(30), nullable=True),
    Column("PROGRESS_PCT", Integer, nullable=False, default=0),
    Column("REPORT_JSON", JsonText, nullable=True),
    # Task 63: tiến độ checklist từng bước con của phiên migration (JSON).
    Column("CHECKLIST_JSON", JsonText, nullable=True),
    Column("OLD_SQLITE_PATH", String(400), nullable=True),
    Column("OLD_SQLITE_DELETED_AT", DateTime, nullable=True),
    Column("ERROR_MSG", Text, nullable=True),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("FINISHED_AT", DateTime, nullable=True),
)

# 9. Dynamic Reporting (task 21, spec 12a). Tên bảng/cột HOA, ≤ 30 ký tự.
# RECON_REPORT_TEMPLATE.ACTIVE_VERSION_ID trỏ tới RECON_RPT_TPL_VER:
# vòng FK hai chiều, create_all tự xử lý bằng ALTER TABLE.
recon_report = Table(
    "RECON_REPORT",
    metadata,
    pk_id_column(),
    Column("CODE", String(60), nullable=False, unique=True),
    Column("NAME", String(200), nullable=False),
    Column("CATEGORY_CODE", String(60), nullable=True),
    Column("OWNER", String(60), nullable=False),
    Column("DESCRIPTION", String(500), nullable=True),
    Column("DEFAULT_FAVORITE", String(1), nullable=False, default="N"),
    Column("IS_VISIBLE", String(1), nullable=False, default="Y"),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    Column("EXT_ATTRS", Text, nullable=True),
)

recon_report_template = Table(
    "RECON_REPORT_TEMPLATE",
    metadata,
    pk_id_column(),
    Column("REPORT_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_REPORT.ID"), nullable=False),
    Column("CODE", String(60), nullable=False),
    Column("NAME", String(200), nullable=False),
    Column("DISPLAY_ORDER", Integer, nullable=False, default=10),
    Column(
        "ACTIVE_VERSION_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_TPL_VER.ID"),
        nullable=True,
    ),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    UniqueConstraint("REPORT_ID", "CODE", name="uq_recon_report_template_report_code"),
)

recon_rpt_tpl_ver = Table(
    "RECON_RPT_TPL_VER",
    metadata,
    pk_id_column(),
    Column(
        "TEMPLATE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_REPORT_TEMPLATE.ID"),
        nullable=False,
    ),
    Column("VERSION_NO", Integer, nullable=False),
    Column("STATUS", String(20), nullable=False, default="DRAFT"),
    Column(
        "DATA_SOURCE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_DATA_SOURCE.ID"),
        nullable=True,
    ),
    Column(
        "MODEL_VERSION_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_MODEL_VER.ID", name="fk_recon_rpt_tpl_ver_model_ver"),
        nullable=True,
    ),
    Column("SOURCE_TYPE", String(20), nullable=True),
    Column("SQL_TEXT", Text, nullable=True),
    Column("SOURCE_OWNER", String(60), nullable=True),
    Column("SOURCE_OBJECT", String(128), nullable=True),
    Column("TIMEOUT_SEC", Integer, nullable=False, default=300),
    Column("PREVIEW_MAX_ROWS", Integer, nullable=False, default=100),
    Column("EXPORT_MAX_ROWS", Integer, nullable=False, default=1000000),
    Column("SQL_HASH", String(64), nullable=True),
    Column("ACTIVATED_BY", String(60), nullable=True),
    Column("ACTIVATED_AT", DateTime, nullable=True),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    UniqueConstraint("TEMPLATE_ID", "VERSION_NO", name="uq_recon_rpt_tpl_ver_template_version"),
    CheckConstraint(
        "STATUS IN ('DRAFT', 'DRY_RUN_OK', 'ACTIVE', 'ARCHIVED')",
        name="ck_recon_rpt_tpl_ver_status",
    ),
    CheckConstraint(
        "SOURCE_TYPE IS NULL OR SOURCE_TYPE IN ('CUSTOM_SQL', 'VIEW', 'TABLE', 'SEMANTIC_MODEL')",
        name="ck_recon_rpt_tpl_ver_source_type",
    ),
)

recon_rpt_shared_lov = Table(
    "RECON_RPT_SHARED_LOV",
    metadata,
    pk_id_column(),
    Column("CODE", String(60), nullable=False),
    Column("NAME", String(200), nullable=False),
    Column("DESCRIPTION", String(1000), nullable=True),
    Column("LOV_TYPE", String(20), nullable=False, default="STATIC"),
    Column(
        "DATA_SOURCE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_DATA_SOURCE.ID", name="fk_recon_rpt_shared_lov_ds"),
        nullable=True,
    ),
    Column("SQL_TEXT", Text, nullable=True),
    Column("LOOKUP_TYPE", String(60), nullable=True),
    Column("STATIC_JSON", JsonText, nullable=True),
    Column("CACHE_SECONDS", Integer, nullable=False, default=300),
    Column("MAX_ROWS", Integer, nullable=False, default=5000),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
    Column("EXT_ATTRS", Text, nullable=True),
    *_audit_columns(),
    UniqueConstraint("CODE", name="uq_recon_rpt_shared_lov_code"),
    CheckConstraint(
        "LOV_TYPE IN ('STATIC', 'SQL', 'LOOKUP')",
        name="ck_recon_rpt_shared_lov_type",
    ),
    CheckConstraint("CACHE_SECONDS BETWEEN 0 AND 3600", name="ck_recon_rpt_shared_lov_cache"),
    CheckConstraint("MAX_ROWS > 0", name="ck_recon_rpt_shared_lov_max_rows"),
    CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_rpt_shared_lov_active"),
)

recon_rpt_param = Table(
    "RECON_RPT_PARAM",
    metadata,
    pk_id_column(),
    Column(
        "VERSION_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_TPL_VER.ID"),
        nullable=False,
    ),
    Column("CODE", String(60), nullable=False),
    Column("LABEL", String(200), nullable=False),
    Column("DATA_TYPE", String(30), nullable=False),
    Column("CONTROL_TYPE", String(30), nullable=False),
    Column("REQUIRED", String(1), nullable=False, default="N"),
    Column("DEFAULT_TYPE", String(20), nullable=True),
    Column("DEFAULT_VALUE", String(500), nullable=True),
    Column("DISPLAY_ROW", Integer, nullable=False, default=1),
    Column("DISPLAY_ORDER", Integer, nullable=False, default=10),
    Column("GRID_SPAN", Integer, nullable=False, default=6),
    Column("FILTER_COLUMN", String(128), nullable=True),
    Column("FILTER_OPERATOR", String(20), nullable=True),
    Column("IS_VISIBLE", String(1), nullable=False, default="Y"),
    UniqueConstraint("VERSION_ID", "CODE", name="uq_recon_rpt_param_version_code"),
    CheckConstraint("GRID_SPAN BETWEEN 1 AND 12", name="ck_recon_rpt_param_grid_span"),
    CheckConstraint("DISPLAY_ROW >= 1", name="ck_recon_rpt_param_display_row"),
    CheckConstraint(
        "FILTER_OPERATOR IS NULL OR FILTER_OPERATOR IN ('=', '>=', '<=', 'BETWEEN', 'IN', 'LIKE_PREFIX', 'IS_NULL')",
        name="ck_recon_rpt_param_filter_operator",
    ),
)

recon_rpt_param_lov = Table(
    "RECON_RPT_PARAM_LOV",
    metadata,
    Column(
        "PARAM_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_PARAM.ID", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("LOV_TYPE", String(20), nullable=False, default="NONE"),
    Column(
        "DATA_SOURCE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_DATA_SOURCE.ID"),
        nullable=True,
    ),
    Column("SQL_TEXT", Text, nullable=True),
    Column("LOOKUP_TYPE", String(60), nullable=True),
    Column("STATIC_JSON", JsonText, nullable=True),
    Column("CACHE_SECONDS", Integer, nullable=False, default=300),
    Column("MAX_ROWS", Integer, nullable=False, default=5000),
    Column(
        "SHARED_LOV_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_SHARED_LOV.ID", name="fk_recon_rpt_param_lov_shared"),
        nullable=True,
    ),
    CheckConstraint(
        "LOV_TYPE IN ('NONE', 'STATIC', 'SQL', 'LOOKUP', 'SHARED')",
        name="ck_recon_rpt_param_lov_type",
    ),
    CheckConstraint("CACHE_SECONDS BETWEEN 0 AND 3600", name="ck_recon_rpt_param_lov_cache"),
    CheckConstraint("MAX_ROWS > 0", name="ck_recon_rpt_param_lov_max_rows"),
)

recon_rpt_column = Table(
    "RECON_RPT_COLUMN",
    metadata,
    pk_id_column(),
    Column(
        "VERSION_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_TPL_VER.ID"),
        nullable=False,
    ),
    Column("FIELD_NAME", String(128), nullable=False),
    Column("LABEL", String(200), nullable=False),
    Column("DATA_TYPE", String(30), nullable=False),
    Column("DISPLAY_ORDER", Integer, nullable=False, default=10),
    Column("WEB_VISIBLE", String(1), nullable=False, default="Y"),
    Column("EXCEL_VISIBLE", String(1), nullable=False, default="Y"),
    Column("FORMAT_MASK", String(100), nullable=True),
    Column("ALIGNMENT", String(10), nullable=False, default="LEFT"),
    Column("WIDTH", Integer, nullable=True),
    Column("IS_TOTAL", String(1), nullable=False, default="N"),
    UniqueConstraint("VERSION_ID", "FIELD_NAME", name="uq_recon_rpt_column_version_field"),
    CheckConstraint(
        "ALIGNMENT IN ('LEFT', 'CENTER', 'RIGHT')",
        name="ck_recon_rpt_column_alignment",
    ),
)

recon_report_run = Table(
    "RECON_REPORT_RUN",
    metadata,
    pk_id_column(),
    Column("REPORT_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_REPORT.ID"), nullable=False),
    Column(
        "TEMPLATE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_REPORT_TEMPLATE.ID"),
        nullable=False,
    ),
    Column(
        "VERSION_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_TPL_VER.ID"),
        nullable=False,
    ),
    Column(
        "VISUAL_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_VISUAL.ID", name="fk_recon_report_run_visual"),
        nullable=True,
    ),
    Column("QUERY_SPEC_JSON", JsonText, nullable=True),
    Column("PARAMS_JSON", JsonText, nullable=False),
    Column("STATUS", String(30), nullable=False, default="QUEUED"),
    Column("ROW_COUNT", Integer, nullable=True),
    Column("QUERY_MS", Integer, nullable=True),
    Column("ERROR_CODE", String(60), nullable=True),
    Column("ERROR_MESSAGE", String(500), nullable=True),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("FINISHED_AT", DateTime, nullable=True),
    CheckConstraint(
        "STATUS IN ('QUEUED', 'RUNNING', 'DONE', 'FAILED', 'CANCELLED')",
        name="ck_recon_report_run_status",
    ),
)

recon_rpt_export = Table(
    "RECON_RPT_EXPORT",
    metadata,
    pk_id_column(),
    Column("RUN_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_REPORT_RUN.ID"), nullable=False),
    Column("FORMAT", String(10), nullable=False),
    Column("STATUS", String(30), nullable=False, default="QUEUED"),
    Column("FILE_PATH", String(500), nullable=True),
    Column("FILE_SIZE", BigInteger, nullable=True),
    Column("FILE_HASH", String(128), nullable=True),
    Column("PART_COUNT", Integer, nullable=False, default=1),
    Column("ROW_COUNT", Integer, nullable=True),
    # Task 40 (migration 0007): tiến độ export % thật + bước hiện tại.
    Column("PROGRESS_PCT", Integer, nullable=False, default=0),
    Column("PROGRESS_STEP", String(200), nullable=True),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("FINISHED_AT", DateTime, nullable=True),
    Column("ERROR_MESSAGE", String(500), nullable=True),
    # Task 26 (migration 0005): worker claim nguyên tử + heartbeat.
    Column("LOCKED_BY", String(60), nullable=True),
    Column("LOCKED_AT", DateTime, nullable=True),
    Column("HEARTBEAT_AT", DateTime, nullable=True),
    CheckConstraint("FORMAT IN ('XLSX', 'CSV', 'ZIP')", name="ck_recon_rpt_export_format"),
    CheckConstraint(
        "STATUS IN ('QUEUED', 'RUNNING', 'DONE', 'FAILED', 'CANCELLED')",
        name="ck_recon_rpt_export_status",
    ),
)

recon_rpt_favorite = Table(
    "RECON_RPT_FAVORITE",
    metadata,
    Column("USER_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_USER.ID"), primary_key=True),
    Column("REPORT_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_REPORT.ID"), primary_key=True),
    Column("CREATED_AT", DateTime, nullable=False),
)

recon_rpt_preset = Table(
    "RECON_RPT_PRESET",
    metadata,
    pk_id_column(),
    Column("USER_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_USER.ID"), nullable=False),
    Column("REPORT_ID", BigInteger().with_variant(Integer, "sqlite"), ForeignKey("RECON_REPORT.ID"), nullable=False),
    Column(
        "TEMPLATE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_REPORT_TEMPLATE.ID"),
        nullable=False,
    ),
    Column("NAME", String(200), nullable=False),
    Column("PARAMS_JSON", JsonText, nullable=False),
    Column("IS_DEFAULT", String(1), nullable=False, default="N"),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
)

recon_rpt_lov_cache = Table(
    "RECON_RPT_LOV_CACHE",
    metadata,
    Column("CACHE_KEY", String(200), primary_key=True),
    Column("PAYLOAD_JSON", JsonText, nullable=False),
    Column("ROW_COUNT", Integer, nullable=False, default=0),
    Column("EXPIRES_AT", DateTime, nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
)

recon_email_template = Table(
    "RECON_EMAIL_TEMPLATE",
    metadata,
    Column("TEMPLATE_CODE", String(60), primary_key=True),
    Column("NAME", String(200), nullable=False),
    Column("FUNCTION_CODE", String(60), nullable=False, index=True),
    Column("SUBJECT_PATTERN", String(500), nullable=False),
    Column("BODY_HTML", Text, nullable=False),
    Column("AVAILABLE_TOKENS", JsonText, nullable=False),
    Column("IS_DEFAULT", String(1), nullable=False, default="N"),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
)

# Task 98: Mail Template Studio (No-Code Email Builder & Multi-Version Engine)
recon_mail_template = Table(
    "RECON_MAIL_TEMPLATE",
    metadata,
    pk_id_column(),
    Column("CODE", String(64), nullable=False, unique=True),
    Column("NAME", String(255), nullable=False),
    Column("DESCRIPTION", String(500), nullable=True),
    Column("MENU_CODE", String(64), nullable=False),
    Column("EVENT_CODE", String(64), nullable=False),
    Column(
        "CURRENT_ACTIVE_VERSION_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_MAIL_TPL_VERSION.ID", use_alter=True, name="fk_recon_mail_template_active_ver"),
        nullable=True,
    ),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    Column("EXT_ATTRS", Text, nullable=True),
    Index("ix_recon_mail_template_event", "EVENT_CODE"),
    Index("ix_recon_mail_template_menu", "MENU_CODE"),
)

recon_mail_tpl_version = Table(
    "RECON_MAIL_TPL_VERSION",
    metadata,
    pk_id_column(),
    Column(
        "TEMPLATE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_MAIL_TEMPLATE.ID"),
        nullable=False,
    ),
    Column("VERSION_NO", Integer, nullable=False),
    Column("STATUS", String(20), nullable=False, default="DRAFT"),
    Column("EVENT_SCHEMA_VERSION", Integer, nullable=False, default=1),
    Column("SUBJECT_TEMPLATE", String(255), nullable=False),
    Column("PREHEADER_TEMPLATE", String(150), nullable=True),
    Column("DESIGN_JSON", JsonText, nullable=False),
    Column("RENDERED_HTML", Text, nullable=True),
    Column("PLAIN_TEXT", Text, nullable=True),
    Column("DESIGN_HASH", String(64), nullable=True),
    Column("RENDERER_VERSION", String(20), nullable=True),
    Column("VALIDATION_JSON", JsonText, nullable=True),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("ACTIVATED_BY", String(60), nullable=True),
    Column("ACTIVATED_AT", DateTime, nullable=True),
    Column("ARCHIVED_AT", DateTime, nullable=True),
    UniqueConstraint("TEMPLATE_ID", "VERSION_NO", name="uq_recon_mail_tpl_version_no"),
    CheckConstraint(
        "STATUS IN ('DRAFT', 'ACTIVE', 'ARCHIVED', 'INVALID')",
        name="ck_recon_mail_tpl_version_status",
    ),
    Index("ix_recon_mail_tpl_ver_tmpl_status", "TEMPLATE_ID", "STATUS"),
)

recon_mail_rule_binding = Table(
    "RECON_MAIL_RULE_BINDING",
    metadata,
    Column("RULE_ID", String(64), primary_key=True),
    Column(
        "TEMPLATE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_MAIL_TEMPLATE.ID"),
        nullable=False,
    ),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
)

# Task 106 (REPORT-STUDIO-01A): Semantic Model Core
recon_rpt_model = Table(
    "RECON_RPT_MODEL",
    metadata,
    pk_id_column(),
    Column("CODE", String(60), nullable=False),
    Column("NAME", String(200), nullable=False),
    Column("DESCRIPTION", String(500), nullable=True),
    Column(
        "DATA_SOURCE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_DATA_SOURCE.ID", name="fk_recon_rpt_model_ds"),
        nullable=False,
    ),
    Column(
        "ACTIVE_VERSION_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_MODEL_VER.ID", use_alter=True, name="fk_recon_rpt_model_active_ver"),
        nullable=True,
    ),
    Column("IS_ARCHIVED", String(1), nullable=False, default="N"),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    Column("EXT_ATTRS", Text, nullable=True),
    UniqueConstraint("CODE", name="uq_recon_rpt_model_code"),
    CheckConstraint("IS_ARCHIVED IN ('Y', 'N')", name="ck_recon_rpt_model_archived"),
)

recon_rpt_model_ver = Table(
    "RECON_RPT_MODEL_VER",
    metadata,
    pk_id_column(),
    Column(
        "MODEL_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_MODEL.ID", name="fk_recon_rpt_model_ver_model"),
        nullable=False,
    ),
    Column("VERSION_NO", Integer, nullable=False),
    Column("STATUS", String(20), nullable=False, default="DRAFT"),
    Column("CHANGE_NOTE", String(500), nullable=True),
    Column("VALIDATION_JSON", JsonText, nullable=True),
    Column("PUBLISHED_BY", String(60), nullable=True),
    Column("PUBLISHED_AT", DateTime, nullable=True),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    UniqueConstraint("MODEL_ID", "VERSION_NO", name="uq_recon_rpt_model_ver_no"),
    CheckConstraint(
        "STATUS IN ('DRAFT', 'VALIDATED', 'ACTIVE', 'ARCHIVED')",
        name="ck_recon_rpt_model_ver_status",
    ),
    Index("ix_recon_rpt_model_ver_status", "MODEL_ID", "STATUS"),
)

recon_rpt_model_table = Table(
    "RECON_RPT_MODEL_TABLE",
    metadata,
    pk_id_column(),
    Column(
        "MODEL_VERSION_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_MODEL_VER.ID", name="fk_recon_rpt_model_tbl_ver"),
        nullable=False,
    ),
    Column("SOURCE_OWNER", String(60), nullable=True),
    Column("SOURCE_OBJECT", String(128), nullable=False),
    Column("OBJECT_TYPE", String(20), nullable=False, default="TABLE"),
    Column("ALIAS", String(60), nullable=False),
    Column("DISPLAY_NAME", String(200), nullable=False),
    Column("TABLE_ROLE", String(20), nullable=False, default="UNCLASSIFIED"),
    Column("GRAIN_DESC", String(500), nullable=True),
    Column("GRAIN_KEYS_JSON", JsonText, nullable=True),
    Column("DEFAULT_DATE_FIELD", String(128), nullable=True),
    Column("IS_HIDDEN", String(1), nullable=False, default="N"),
    Column("POS_X", Integer, nullable=False, default=0),
    Column("POS_Y", Integer, nullable=False, default=0),
    Column("ROW_ESTIMATE", BigInteger().with_variant(Integer, "sqlite"), nullable=True),
    Column("DESCRIPTION", String(500), nullable=True),
    UniqueConstraint("MODEL_VERSION_ID", "ALIAS", name="uq_recon_rpt_model_tbl_alias"),
    UniqueConstraint("MODEL_VERSION_ID", "SOURCE_OWNER", "SOURCE_OBJECT", name="uq_recon_rpt_model_tbl_src"),
    CheckConstraint("OBJECT_TYPE IN ('TABLE', 'VIEW')", name="ck_recon_rpt_model_tbl_obj_type"),
    CheckConstraint(
        "TABLE_ROLE IN ('FACT', 'DIMENSION', 'BRIDGE', 'UNCLASSIFIED')",
        name="ck_recon_rpt_model_tbl_role",
    ),
    CheckConstraint("IS_HIDDEN IN ('Y', 'N')", name="ck_recon_rpt_model_tbl_hidden"),
    Index("ix_recon_rpt_model_tbl_ver", "MODEL_VERSION_ID"),
)

recon_rpt_model_rel = Table(
    "RECON_RPT_MODEL_REL",
    metadata,
    pk_id_column(),
    Column(
        "MODEL_VERSION_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_MODEL_VER.ID", name="fk_recon_rpt_model_rel_ver"),
        nullable=False,
    ),
    Column("NAME", String(120), nullable=False),
    Column(
        "FROM_TABLE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_MODEL_TABLE.ID", name="fk_recon_rpt_model_rel_from"),
        nullable=False,
    ),
    Column("FROM_COLUMN", String(128), nullable=False),
    Column(
        "TO_TABLE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_MODEL_TABLE.ID", name="fk_recon_rpt_model_rel_to"),
        nullable=False,
    ),
    Column("TO_COLUMN", String(128), nullable=False),
    Column("CARDINALITY", String(20), nullable=False, default="MANY_TO_ONE"),
    Column("JOIN_TYPE", String(20), nullable=False, default="LEFT_OUTER"),
    Column("CROSS_FILTER", String(20), nullable=False, default="SINGLE"),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
    Column("VALIDATION_STATUS", String(20), nullable=True),
    Column("VALIDATION_JSON", JsonText, nullable=True),
    CheckConstraint("CARDINALITY IN ('MANY_TO_ONE', 'ONE_TO_ONE')", name="ck_recon_rpt_model_rel_card"),
    CheckConstraint("JOIN_TYPE IN ('LEFT_OUTER', 'INNER')", name="ck_recon_rpt_model_rel_join"),
    CheckConstraint("CROSS_FILTER IN ('SINGLE')", name="ck_recon_rpt_model_rel_cf"),
    CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_rpt_model_rel_active"),
    Index("ix_recon_rpt_model_rel_ver", "MODEL_VERSION_ID"),
)

recon_rpt_model_field = Table(
    "RECON_RPT_MODEL_FIELD",
    metadata,
    pk_id_column(),
    Column(
        "TABLE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_MODEL_TABLE.ID", name="fk_recon_rpt_model_fld_tbl"),
        nullable=False,
    ),
    Column("SOURCE_COLUMN", String(128), nullable=False),
    Column("FIELD_CODE", String(128), nullable=False),
    Column("DISPLAY_NAME", String(200), nullable=False),
    Column("DESCRIPTION", String(500), nullable=True),
    Column("DATA_TYPE", String(30), nullable=False),
    Column("FIELD_ROLE", String(30), nullable=False, default="DIMENSION"),
    Column("DEFAULT_AGG", String(20), nullable=False, default="NONE"),
    Column("FORMAT_MASK", String(100), nullable=True),
    Column("IS_VISIBLE", String(1), nullable=False, default="Y"),
    Column("IS_FILTERABLE", String(1), nullable=False, default="Y"),
    Column("IS_PK", String(1), nullable=False, default="N"),
    Column("IS_FK", String(1), nullable=False, default="N"),
    Column(
        "SORT_BY_FIELD_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_MODEL_FIELD.ID", name="fk_recon_rpt_model_fld_sort"),
        nullable=True,
    ),
    Column("FOLDER", String(100), nullable=True),
    Column("ENABLE_DATE_HIERARCHY", String(1), nullable=False, default="N"),
    Column("SENSITIVITY", String(20), nullable=False, default="NORMAL"),
    Column("DISPLAY_ORDER", Integer, nullable=False, default=10),
    Column("AI_SYNONYMS", String(500), nullable=True),
    UniqueConstraint("TABLE_ID", "FIELD_CODE", name="uq_recon_rpt_model_fld_code"),
    UniqueConstraint("TABLE_ID", "SOURCE_COLUMN", name="uq_recon_rpt_model_fld_col"),
    CheckConstraint(
        "FIELD_ROLE IN ('DIMENSION', 'MEASURE_CANDIDATE', 'KEY', 'HIDDEN')",
        name="ck_recon_rpt_model_fld_role",
    ),
    CheckConstraint(
        "DEFAULT_AGG IN ('NONE', 'SUM', 'AVG', 'MIN', 'MAX', 'COUNT', 'COUNT_DISTINCT')",
        name="ck_recon_rpt_model_fld_agg",
    ),
    CheckConstraint("IS_VISIBLE IN ('Y', 'N')", name="ck_recon_rpt_model_fld_vis"),
    CheckConstraint("IS_FILTERABLE IN ('Y', 'N')", name="ck_recon_rpt_model_fld_flt"),
    CheckConstraint("IS_PK IN ('Y', 'N')", name="ck_recon_rpt_model_fld_pk"),
    CheckConstraint("IS_FK IN ('Y', 'N')", name="ck_recon_rpt_model_fld_fk"),
    CheckConstraint("ENABLE_DATE_HIERARCHY IN ('Y', 'N')", name="ck_recon_rpt_model_fld_dh"),
    CheckConstraint(
        "SENSITIVITY IN ('NORMAL', 'INTERNAL', 'RESTRICTED')",
        name="ck_recon_rpt_model_fld_sens",
    ),
    Index("ix_recon_rpt_model_fld_tbl", "TABLE_ID"),
)

recon_rpt_model_measure = Table(
    "RECON_RPT_MODEL_MEASURE",
    metadata,
    pk_id_column(),
    Column(
        "MODEL_VERSION_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_MODEL_VER.ID", name="fk_recon_rpt_model_meas_ver"),
        nullable=False,
    ),
    Column(
        "TABLE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_MODEL_TABLE.ID", name="fk_recon_rpt_model_meas_tbl"),
        nullable=True,
    ),
    Column("CODE", String(60), nullable=False),
    Column("NAME", String(200), nullable=False),
    Column("MEASURE_TYPE", String(20), nullable=False, default="SIMPLE"),
    Column(
        "BASE_FIELD_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_MODEL_FIELD.ID", name="fk_recon_rpt_model_meas_fld"),
        nullable=True,
    ),
    Column("AGGREGATION", String(20), nullable=True),
    Column("EXPR_JSON", JsonText, nullable=True),
    Column("FORMAT_MASK", String(100), nullable=True),
    Column("FOLDER", String(100), nullable=True),
    Column("DESCRIPTION", String(500), nullable=True),
    Column("AI_SYNONYMS", String(500), nullable=True),
    UniqueConstraint("MODEL_VERSION_ID", "CODE", name="uq_recon_rpt_model_meas_code"),
    UniqueConstraint("MODEL_VERSION_ID", "NAME", name="uq_recon_rpt_model_meas_name"),
    CheckConstraint("MEASURE_TYPE IN ('SIMPLE', 'CALCULATED')", name="ck_recon_rpt_model_meas_type"),
    CheckConstraint(
        "AGGREGATION IS NULL OR AGGREGATION IN ('SUM', 'AVG', 'MIN', 'MAX', 'COUNT', 'COUNT_DISTINCT')",
        name="ck_recon_rpt_model_meas_agg",
    ),
    Index("ix_recon_rpt_model_meas_ver", "MODEL_VERSION_ID"),
)

recon_rpt_model_rls = Table(
    "RECON_RPT_MODEL_RLS",
    metadata,
    pk_id_column(),
    Column(
        "MODEL_VERSION_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_MODEL_VER.ID", name="fk_recon_rpt_model_rls_ver"),
        nullable=False,
    ),
    Column(
        "TABLE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_MODEL_TABLE.ID", name="fk_recon_rpt_model_rls_tbl"),
        nullable=False,
    ),
    Column("COLUMN_NAME", String(128), nullable=False),
    Column("POLICY_TYPE", String(30), nullable=False, default="OWNER_USERNAME"),
    Column("SCOPE_ATTR", String(60), nullable=True),
    Column("ADMIN_BYPASS", String(1), nullable=False, default="Y"),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
    Column("DESCRIPTION", String(500), nullable=True),
    UniqueConstraint("MODEL_VERSION_ID", "TABLE_ID", "COLUMN_NAME", name="uq_recon_rpt_model_rls_col"),
    CheckConstraint(
        "POLICY_TYPE IN ('OWNER_USERNAME', 'ROLE_LIST', 'ORG_SCOPE_HOOK')",
        name="ck_recon_rpt_model_rls_type",
    ),
    CheckConstraint("ADMIN_BYPASS IN ('Y', 'N')", name="ck_recon_rpt_model_rls_bypass"),
    CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_rpt_model_rls_active"),
    Index("ix_recon_rpt_model_rls_ver", "MODEL_VERSION_ID"),
)

# Report Studio (task 109): visual thuộc một phiên bản template báo cáo
# (RECON_RPT_TPL_VER, SOURCE_TYPE='SEMANTIC_MODEL'); field/measure trong
# visual trỏ sang RECON_RPT_MODEL_FIELD / RECON_RPT_MODEL_MEASURE của
# MODEL_VERSION_ID mà version đó pin.
recon_rpt_visual = Table(
    "RECON_RPT_VISUAL",
    metadata,
    pk_id_column(),
    Column(
        "VERSION_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_TPL_VER.ID", name="fk_recon_rpt_visual_ver"),
        nullable=False,
    ),
    Column("CODE", String(60), nullable=False),
    Column("TITLE", String(200), nullable=False),
    Column("VISUAL_TYPE", String(20), nullable=False),
    Column("DISPLAY_ORDER", Integer, nullable=False, default=10),
    Column("GRID_SPAN", Integer, nullable=False, default=12),
    Column("HEIGHT_SIZE", String(10), nullable=False, default="M"),
    Column("CONFIG_JSON", JsonText, nullable=True),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    UniqueConstraint("VERSION_ID", "CODE", name="uq_recon_rpt_visual_ver_code"),
    CheckConstraint(
        "VISUAL_TYPE IN ('TABLE', 'MATRIX', 'KPI', 'BAR', 'LINE', 'PIE', 'DONUT', 'TREEMAP', 'AREA', 'COMBO')",
        name="ck_recon_rpt_visual_type",
    ),
    CheckConstraint("GRID_SPAN IN (3, 4, 6, 8, 12)", name="ck_recon_rpt_visual_grid_span"),
    CheckConstraint("HEIGHT_SIZE IN ('S', 'M', 'L')", name="ck_recon_rpt_visual_height"),
    Index("ix_recon_rpt_visual_ver", "VERSION_ID"),
)

recon_rpt_visual_field = Table(
    "RECON_RPT_VISUAL_FIELD",
    metadata,
    pk_id_column(),
    Column(
        "VISUAL_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_VISUAL.ID", name="fk_recon_rpt_visual_field_visual", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("WELL_ROLE", String(20), nullable=False),
    Column(
        "FIELD_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_MODEL_FIELD.ID", name="fk_recon_rpt_visual_field_field"),
        nullable=True,
    ),
    Column(
        "MEASURE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_MODEL_MEASURE.ID", name="fk_recon_rpt_visual_field_measure"),
        nullable=True,
    ),
    Column("AGGREGATION", String(20), nullable=True),
    Column("DATE_PART", String(20), nullable=True),
    Column("ALIAS", String(128), nullable=True),
    Column("LABEL_OVERRIDE", String(200), nullable=True),
    Column("FORMAT_MASK", String(100), nullable=True),
    Column("ALIGNMENT", String(10), nullable=True),
    Column("SORT_DIRECTION", String(10), nullable=True),
    Column("DISPLAY_ORDER", Integer, nullable=False, default=10),
    CheckConstraint(
        "AGGREGATION IS NULL OR AGGREGATION IN ('NONE', 'SUM', 'AVG', 'MIN', 'MAX', 'COUNT', 'COUNT_DISTINCT')",
        name="ck_recon_rpt_visual_field_agg",
    ),
    CheckConstraint(
        "DATE_PART IS NULL OR DATE_PART IN ('DAY', 'MONTH', 'QUARTER', 'YEAR')",
        name="ck_recon_rpt_visual_field_date_part",
    ),
    CheckConstraint(
        "ALIGNMENT IS NULL OR ALIGNMENT IN ('LEFT', 'CENTER', 'RIGHT')",
        name="ck_recon_rpt_visual_field_align",
    ),
    CheckConstraint(
        "SORT_DIRECTION IS NULL OR SORT_DIRECTION IN ('ASC', 'DESC')",
        name="ck_recon_rpt_visual_field_sort",
    ),
    Index("ix_recon_rpt_visual_field_vis", "VISUAL_ID"),
)


# ---------------------------------------------------------------------------
# Task 115: Dynamic Form & Form Designer (Metadata + Layout + Versioning)
# ---------------------------------------------------------------------------

recon_df_entity = Table(
    "RECON_DF_ENTITY",
    metadata,
    Column("ENTITY_CODE", String(60), primary_key=True),
    Column("ENTITY_NAME", String(200), nullable=False),
    Column("TABLE_NAME", String(128), nullable=False),
    Column("PK_COLUMN", String(128), nullable=False),
    Column("EXT_COLUMN", String(128), nullable=False, default="EXT_ATTRS"),
    Column("LIST_TITLE_FIELD", String(60), nullable=True),
    Column("LIST_SUBTITLE_FIELD", String(60), nullable=True),
    Column("MENU_CODE", String(60), nullable=True),
    Column("IS_ACTIVE", Integer, nullable=False, default=1),
    Column("CREATED_BY", String(64), nullable=True),
    Column("CREATED_AT", DateTime, nullable=True),
    Column("UPDATED_BY", String(64), nullable=True),
    Column("UPDATED_AT", DateTime, nullable=True),
    CheckConstraint("IS_ACTIVE IN (0, 1)", name="ck_recon_df_entity_active"),
)

recon_df_field = Table(
    "RECON_DF_FIELD",
    metadata,
    Column(
        "ENTITY_CODE",
        String(60),
        ForeignKey("RECON_DF_ENTITY.ENTITY_CODE", name="fk_recon_df_field_entity", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("FIELD_CODE", String(60), primary_key=True),
    Column("LABEL", String(200), nullable=False),
    Column("HELP_TEXT", String(500), nullable=True),
    Column("DATA_TYPE", String(20), nullable=False),
    Column("STORAGE", String(10), nullable=False, default="EXT"),
    Column("COLUMN_NAME", String(128), nullable=True),
    Column("REQUIRED", Integer, nullable=False, default=0),
    Column("DEFAULT_VALUE", Text, nullable=True),
    Column("LOV_CODE", String(60), nullable=True),
    Column("LOV_BINDS_JSON", Text, nullable=True),
    Column("FORMAT_JSON", Text, nullable=True),
    Column("VALIDATION_JSON", Text, nullable=True),
    Column("VISIBLE_WHEN", Text, nullable=True),
    Column("READONLY_WHEN", Text, nullable=True),
    Column("READONLY", Integer, nullable=False, default=0),
    Column("IMMUTABLE_ON_EDIT", Integer, nullable=False, default=0),
    Column("SEARCHABLE", Integer, nullable=False, default=0),
    Column("SHOW_IN_LIST", Integer, nullable=False, default=0),
    Column("ROLE_RULES_JSON", Text, nullable=True),
    Column("STATUS", String(20), nullable=False, default="ACTIVE"),
    Column("CREATED_BY", String(64), nullable=True),
    Column("CREATED_AT", DateTime, nullable=True),
    Column("UPDATED_BY", String(64), nullable=True),
    Column("UPDATED_AT", DateTime, nullable=True),
    CheckConstraint(
        "DATA_TYPE IN ('TEXT', 'TEXTAREA', 'NUMBER', 'DATE', 'BOOL', 'LOV', 'MULTI_LOV', 'CODE_SQL')",
        name="ck_recon_df_field_dtype",
    ),
    CheckConstraint("STORAGE IN ('CORE', 'EXT')", name="ck_recon_df_field_storage"),
    CheckConstraint("REQUIRED IN (0, 1)", name="ck_recon_df_field_required"),
    CheckConstraint("READONLY IN (0, 1)", name="ck_recon_df_field_readonly"),
    CheckConstraint("IMMUTABLE_ON_EDIT IN (0, 1)", name="ck_recon_df_field_immutable"),
    CheckConstraint("SEARCHABLE IN (0, 1)", name="ck_recon_df_field_searchable"),
    CheckConstraint("SHOW_IN_LIST IN (0, 1)", name="ck_recon_df_field_show_list"),
    CheckConstraint("STATUS IN ('ACTIVE', 'INACTIVE')", name="ck_recon_df_field_status"),
)

recon_df_layout = Table(
    "RECON_DF_LAYOUT",
    metadata,
    Column(
        "ENTITY_CODE",
        String(60),
        ForeignKey("RECON_DF_ENTITY.ENTITY_CODE", name="fk_recon_df_layout_entity", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("VERSION", Integer, primary_key=True),
    Column("STATUS", String(20), nullable=False),
    Column("LAYOUT_JSON", Text, nullable=False),
    Column("FIELDS_JSON", Text, nullable=True),
    Column("NOTE", String(500), nullable=True),
    Column("PUBLISHED_BY", String(64), nullable=True),
    Column("PUBLISHED_AT", DateTime, nullable=True),
    Column("UPDATED_BY", String(64), nullable=True),
    Column("UPDATED_AT", DateTime, nullable=True),
    CheckConstraint("STATUS IN ('DRAFT', 'PUBLISHED', 'ARCHIVED')", name="ck_recon_df_layout_status"),
    Index("ix_recon_df_layout_ent_status", "ENTITY_CODE", "STATUS"),
)


# ---------------------------------------------------------------------------
# Task 120 (DATA-HUB-01): Dataset Core & Lịch sử nạp trên RECON_APP
# ---------------------------------------------------------------------------

recon_dataset = Table(
    "RECON_DATASET",
    metadata,
    pk_id_column(),
    Column("CODE", String(60), nullable=False),
    Column("NAME", String(200), nullable=False),
    Column("DESCRIPTION", String(500), nullable=True),
    Column("TABLE_NAME", String(60), nullable=False),
    Column("BUSINESS_KEYS_JSON", JsonText, nullable=True),
    Column("PARTITION_COL", String(60), nullable=True),
    Column("ORG_COL", String(60), nullable=True),
    Column("DEFAULT_WRITE_MODE", String(20), nullable=False, default="APPEND"),
    Column("ROW_COUNT_CACHED", BigInteger().with_variant(Integer, "sqlite"), nullable=False, default=0),
    Column("LAST_INGESTED_AT", DateTime, nullable=True),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    Column("EXT_ATTRS", Text, nullable=True),
    UniqueConstraint("CODE", name="uq_recon_dataset_code"),
    UniqueConstraint("TABLE_NAME", name="uq_recon_dataset_tbl"),
    CheckConstraint(
        "DEFAULT_WRITE_MODE IN ('APPEND', 'UPSERT', 'REPLACE_RANGE', 'TRUNCATE_LOAD')",
        name="ck_recon_dataset_write_mode",
    ),
    CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_dataset_active"),
)

recon_dataset_col = Table(
    "RECON_DATASET_COL",
    metadata,
    pk_id_column(),
    Column(
        "DATASET_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_DATASET.ID", name="fk_recon_dataset_col_ds"),
        nullable=False,
    ),
    Column("COL_NAME", String(60), nullable=False),
    Column("LABEL", String(200), nullable=False),
    Column("DATA_TYPE", String(20), nullable=False),
    Column("MAX_LENGTH", Integer, nullable=True),
    Column("PRECISION", Integer, nullable=True),
    Column("SCALE", Integer, nullable=True),
    Column("IS_REQUIRED", String(1), nullable=False, default="N"),
    Column("IS_BUSINESS_KEY", String(1), nullable=False, default="N"),
    Column("FORMAT_HINT", String(60), nullable=True),
    Column("NORM_RULES_JSON", JsonText, nullable=True),
    Column("DISPLAY_ORDER", Integer, nullable=False, default=10),
    UniqueConstraint("DATASET_ID", "COL_NAME", name="uq_recon_dataset_col_name"),
    CheckConstraint(
        "DATA_TYPE IN ('STRING', 'NUMBER', 'DATE', 'DATETIME')",
        name="ck_recon_dataset_col_dtype",
    ),
    CheckConstraint("IS_REQUIRED IN ('Y', 'N')", name="ck_recon_dataset_col_req"),
    CheckConstraint("IS_BUSINESS_KEY IN ('Y', 'N')", name="ck_recon_dataset_col_bkey"),
    Index("ix_recon_dataset_col_ds", "DATASET_ID"),
)

recon_ingest_batch = Table(
    "RECON_INGEST_BATCH",
    metadata,
    pk_id_column(),
    Column(
        "DATASET_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_DATASET.ID", name="fk_recon_ingest_batch_ds"),
        nullable=False,
    ),
    Column("FLOW_ID", BigInteger().with_variant(Integer, "sqlite"), nullable=True),
    Column("SOURCE_TYPE", String(20), nullable=False),
    Column("SOURCE_REF", String(200), nullable=True),
    Column("STORAGE_PATH", String(500), nullable=True),
    Column("WRITE_MODE", String(20), nullable=False),
    Column("RANGE_FROM", String(60), nullable=True),
    Column("RANGE_TO", String(60), nullable=True),
    Column("STATUS", String(20), nullable=False, default="QUEUED"),
    Column("TOTAL_ROWS", Integer, nullable=False, default=0),
    Column("INSERTED_ROWS", Integer, nullable=False, default=0),
    Column("UPDATED_ROWS", Integer, nullable=False, default=0),
    Column("DELETED_ROWS", Integer, nullable=False, default=0),
    Column("REJECTED_ROWS", Integer, nullable=False, default=0),
    Column("ERROR_CODE", String(60), nullable=True),
    Column("ERROR_MESSAGE", String(1000), nullable=True),
    Column("ERROR_SAMPLE_JSON", JsonText, nullable=True),
    Column("STARTED_AT", DateTime, nullable=True),
    Column("FINISHED_AT", DateTime, nullable=True),
    Column("ROLLED_BACK_AT", DateTime, nullable=True),
    Column("ROLLED_BACK_BY", String(60), nullable=True),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("REQUEST_META_JSON", JsonText, nullable=True),
    Column("PAGES_FETCHED", Integer, nullable=True),
    Column("TOTAL_PAGES_HINT", Integer, nullable=True),
    Column("TOTAL_RECORDS_HINT", Integer, nullable=True),
    CheckConstraint(
        "SOURCE_TYPE IN ('FILE_UPLOAD', 'REST_API', 'WEBHOOK', 'INBOUND_API')",
        name="ck_recon_ingest_batch_src",
    ),
    CheckConstraint(
        "WRITE_MODE IN ('APPEND', 'UPSERT', 'REPLACE_RANGE', 'TRUNCATE_LOAD', 'DELETE', 'ACTION_DRIVEN', 'REPLACE_BY_PARENT_KEY')",
        name="ck_recon_ingest_batch_wmode",
    ),
    CheckConstraint(
        "STATUS IN ('QUEUED', 'PROCESSING', 'DONE', 'FAILED', 'ROLLED_BACK')",
        name="ck_recon_ingest_batch_status",
    ),
    Index("ix_recon_ingest_batch_ds_created", "DATASET_ID", "CREATED_AT"),
)


# ---------------------------------------------------------------------------
# Task 121 (DATA-HUB-01): REST API Connector & Luồng tích hợp (Integration Flow)
# ---------------------------------------------------------------------------

recon_api_connector = Table(
    "RECON_API_CONNECTOR",
    metadata,
    pk_id_column(),
    Column("CODE", String(60), nullable=False),
    Column("NAME", String(200), nullable=False),
    Column("DESCRIPTION", String(500), nullable=True),
    Column("BASE_URL", String(1000), nullable=False),
    Column("AUTH_TYPE", String(30), nullable=False, default="NONE"),
    Column("AUTH_CONFIG_ENC", Text, nullable=True),
    Column("DEFAULT_HEADERS_JSON", JsonText, nullable=True),
    Column("TIMEOUT_SEC", Integer, nullable=False, default=30),
    Column("VERIFY_SSL", String(1), nullable=False, default="Y"),
    Column("ALLOW_PRIVATE_NET", String(1), nullable=False, default="N"),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    Column("EXT_ATTRS", Text, nullable=True),
    UniqueConstraint("CODE", name="uq_recon_api_conn_code"),
    CheckConstraint(
        "AUTH_TYPE IN ('NONE', 'API_KEY', 'BEARER', 'BASIC', 'OAUTH2_CLIENT_CREDENTIALS', 'SESSION_TOKEN')",
        name="ck_recon_api_conn_auth",
    ),
    CheckConstraint("TIMEOUT_SEC BETWEEN 1 AND 120", name="ck_recon_api_conn_timeout"),
    CheckConstraint("VERIFY_SSL IN ('Y', 'N')", name="ck_recon_api_conn_ssl"),
    CheckConstraint("ALLOW_PRIVATE_NET IN ('Y', 'N')", name="ck_recon_api_conn_privnet"),
    CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_api_conn_active"),
)

recon_integration_flow = Table(
    "RECON_INTEGRATION_FLOW",
    metadata,
    pk_id_column(),
    Column("CODE", String(60), nullable=False),
    Column("NAME", String(200), nullable=False),
    Column("DESCRIPTION", String(500), nullable=True),
    Column("SOURCE_TYPE", String(20), nullable=False),
    Column(
        "API_CONNECTOR_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_API_CONNECTOR.ID", name="fk_recon_int_flow_conn"),
        nullable=True,
    ),
    Column("SOURCE_CONFIG_JSON", JsonText, nullable=True),
    Column(
        "TARGET_DATASET_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_DATASET.ID", name="fk_recon_int_flow_ds"),
        nullable=False,
    ),
    Column("WRITE_MODE", String(20), nullable=False, default="APPEND"),
    Column("DEDUP_POLICY", String(20), nullable=False, default="LAST_WINS"),
    Column("RANGE_MODE", String(20), nullable=False, default="PAYLOAD_MIN_MAX"),
    Column("FIELD_MAPPING_JSON", JsonText, nullable=True),
    Column("SCHEDULE_ENABLED", String(1), nullable=False, default="N"),
    Column("CRON_EXPR", String(100), nullable=True),
    Column("NEXT_RUN_AT", DateTime, nullable=True),
    Column("LAST_RUN_AT", DateTime, nullable=True),
    Column("LOCKED_BY", String(100), nullable=True),
    Column("LOCKED_AT", DateTime, nullable=True),
    Column("POST_ACTION_TYPE", String(30), nullable=False, default="NONE"),
    Column("POST_ACTION_CONFIG_JSON", JsonText, nullable=True),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    Column("EXT_ATTRS", Text, nullable=True),
    UniqueConstraint("CODE", name="uq_recon_int_flow_code"),
    CheckConstraint(
        "SOURCE_TYPE IN ('REST_API', 'FILE_DROP', 'WEBHOOK')",
        name="ck_recon_int_flow_src",
    ),
    CheckConstraint(
        "WRITE_MODE IN ('APPEND', 'UPSERT', 'REPLACE_RANGE', 'TRUNCATE_LOAD')",
        name="ck_recon_int_flow_wmode",
    ),
    CheckConstraint(
        "DEDUP_POLICY IN ('LAST_WINS', 'REJECT_DUPLICATE')",
        name="ck_recon_int_flow_dedup",
    ),
    CheckConstraint(
        "RANGE_MODE IN ('PAYLOAD_MIN_MAX', 'FLOW_WINDOW')",
        name="ck_recon_int_flow_rmode",
    ),
    CheckConstraint("SCHEDULE_ENABLED IN ('Y', 'N')", name="ck_recon_int_flow_sched"),
    CheckConstraint(
        "POST_ACTION_TYPE IN ('NONE', 'TRIGGER_TEMPLATE_RUN', 'TRIGGER_BATCH_RUN')",
        name="ck_recon_int_flow_pact",
    ),
    CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_int_flow_active"),
    Index("ix_recon_int_flow_ds", "TARGET_DATASET_ID"),
    Index("ix_recon_int_flow_sched_next", "SCHEDULE_ENABLED", "IS_ACTIVE", "NEXT_RUN_AT"),
)


# ---------------------------------------------------------------------------
# Task 122 (DATA-HUB-01): Inbound Webhook Endpoint & Inbox Queue
# ---------------------------------------------------------------------------

recon_webhook_endpoint = Table(
    "RECON_WEBHOOK_ENDPOINT",
    metadata,
    pk_id_column(),
    Column("CODE", String(60), nullable=False),
    Column("NAME", String(200), nullable=False),
    Column("DESCRIPTION", String(500), nullable=True),
    Column(
        "FLOW_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_INTEGRATION_FLOW.ID", name="fk_recon_wh_ep_flow"),
        nullable=False,
    ),
    Column("AUTH_MODE", String(20), nullable=False, default="HMAC_SHA256"),
    Column("SECRET_ENC", String(1000), nullable=True),
    Column("SIGNATURE_HEADER", String(100), nullable=False, default="X-Webhook-Signature"),
    Column("TIMESTAMP_HEADER", String(100), nullable=False, default="X-Webhook-Timestamp"),
    Column("MAX_PAYLOAD_BYTES", Integer, nullable=False, default=5242880),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    Column("EXT_ATTRS", Text, nullable=True),
    UniqueConstraint("CODE", name="uq_recon_wh_ep_code"),
    CheckConstraint("AUTH_MODE IN ('HMAC_SHA256', 'BEARER_TOKEN')", name="ck_recon_wh_ep_auth"),
    CheckConstraint("MAX_PAYLOAD_BYTES > 0", name="ck_recon_wh_ep_max_bytes"),
    CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_wh_ep_active"),
    Index("ix_recon_wh_ep_flow", "FLOW_ID"),
)

recon_webhook_inbox = Table(
    "RECON_WEBHOOK_INBOX",
    metadata,
    pk_id_column(),
    Column(
        "ENDPOINT_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_WEBHOOK_ENDPOINT.ID", name="fk_recon_wh_inbox_ep"),
        nullable=False,
    ),
    Column("EVENT_UID", String(128), nullable=True),
    Column("HEADERS_REDACTED_JSON", JsonText, nullable=True),
    Column("PAYLOAD_TEXT", Text, nullable=True),
    Column("STORAGE_PATH", String(500), nullable=True),
    Column("SOURCE_IP", String(64), nullable=True),
    Column("STATUS", String(20), nullable=False, default="PENDING"),
    Column(
        "BATCH_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_INGEST_BATCH.ID", name="fk_recon_wh_inbox_batch"),
        nullable=True,
    ),
    Column("ERROR_MESSAGE", String(1000), nullable=True),
    Column("RECEIVED_AT", DateTime, nullable=False),
    Column("PROCESSED_AT", DateTime, nullable=True),
    Column("RETRY_COUNT", Integer, nullable=False, default=0),
    Column("LOCKED_BY", String(100), nullable=True),
    Column("LOCKED_AT", DateTime, nullable=True),
    UniqueConstraint("ENDPOINT_ID", "EVENT_UID", name="uq_recon_wh_inbox_ep_uid"),
    CheckConstraint(
        "STATUS IN ('PENDING', 'PROCESSING', 'PROCESSED', 'FAILED', 'DUPLICATE')",
        name="ck_recon_wh_inbox_status",
    ),
    Index("ix_recon_wh_inbox_status_rcv", "STATUS", "RECEIVED_AT"),
)


# ---------------------------------------------------------------------------
# Task 123 (DATA-HUB-01): Outbound Webhook Subscription & Outbox Queue
# ---------------------------------------------------------------------------

recon_webhook_subscription = Table(
    "RECON_WEBHOOK_SUBSCRIPTION",
    metadata,
    pk_id_column(),
    Column("CODE", String(60), nullable=False),
    Column("NAME", String(200), nullable=False),
    Column("DESCRIPTION", String(500), nullable=True),
    Column("TARGET_URL", String(1000), nullable=False),
    Column("SECRET_ENC", String(1000), nullable=True),
    Column("DEST_AUTH_TYPE", String(30), nullable=False, default="NONE", server_default="NONE"),
    Column(
        "API_CONNECTOR_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_API_CONNECTOR.ID", ondelete="SET NULL", name="fk_recon_wh_sub_conn"),
        nullable=True,
    ),
    Column("DEST_AUTH_CONFIG_ENC", Text, nullable=True),
    Column("CUSTOM_HEADERS_ENC", Text, nullable=True),
    Column("PAYLOAD_MODE", String(30), nullable=False, default="STANDARD", server_default="STANDARD"),
    Column("PAYLOAD_TEMPLATE", Text, nullable=True),
    Column("EVENTS_JSON", JsonText, nullable=False),
    Column("FILTER_JSON", JsonText, nullable=True),
    Column("TIMEOUT_SEC", Integer, nullable=False, default=10),
    Column("MAX_RETRIES", Integer, nullable=False, default=5),
    Column("ALLOW_PRIVATE_NET", String(1), nullable=False, default="N"),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    Column("EXT_ATTRS", Text, nullable=True),
    UniqueConstraint("CODE", name="uq_recon_wh_sub_code"),
    CheckConstraint(
        "DEST_AUTH_TYPE IN ('NONE', 'API_KEY', 'BEARER', 'BASIC', 'CONNECTOR')",
        name="ck_recon_wh_sub_dest_auth",
    ),
    CheckConstraint(
        "PAYLOAD_MODE IN ('STANDARD', 'DATA_ONLY', 'SLACK_CHAT', 'TEAMS_CARD', 'CUSTOM_JSON')",
        name="ck_recon_wh_sub_payload_mode",
    ),
    CheckConstraint("TIMEOUT_SEC BETWEEN 1 AND 120", name="ck_recon_wh_sub_timeout"),
    CheckConstraint("MAX_RETRIES BETWEEN 0 AND 10", name="ck_recon_wh_sub_retries"),
    CheckConstraint("ALLOW_PRIVATE_NET IN ('Y', 'N')", name="ck_recon_wh_sub_privnet"),
    CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_wh_sub_active"),
)

recon_webhook_outbox = Table(
    "RECON_WEBHOOK_OUTBOX",
    metadata,
    pk_id_column(),
    Column(
        "SUBSCRIPTION_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_WEBHOOK_SUBSCRIPTION.ID", name="fk_recon_wh_outbox_sub"),
        nullable=False,
    ),
    Column("EVENT_TYPE", String(60), nullable=False),
    Column("EVENT_KEY", String(120), nullable=True),
    Column("PAYLOAD_JSON", JsonText, nullable=False),
    Column("STATUS", String(20), nullable=False, default="PENDING"),
    Column("ATTEMPT_COUNT", Integer, nullable=False, default=0),
    Column("NEXT_RETRY_AT", DateTime, nullable=True),
    Column("LAST_HTTP_STATUS", Integer, nullable=True),
    Column("LAST_RESPONSE_SNIPPET", String(1000), nullable=True),
    Column("LAST_ERROR", String(1000), nullable=True),
    Column("LOCKED_BY", String(100), nullable=True),
    Column("LOCKED_AT", DateTime, nullable=True),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("DELIVERED_AT", DateTime, nullable=True),
    CheckConstraint(
        "STATUS IN ('PENDING', 'SENDING', 'DELIVERED', 'DEAD_LETTER')",
        name="ck_recon_wh_outbox_status",
    ),
    Index("ix_recon_wh_outbox_status_next", "STATUS", "NEXT_RETRY_AT"),
    Index("ix_recon_wh_outbox_sub_created", "SUBSCRIPTION_ID", "CREATED_AT"),
)


# ---------------------------------------------------------------------------
# Migration 0031: Nhật ký Request Phân trang của Luồng tích hợp
# ---------------------------------------------------------------------------

recon_flow_request_log = Table(
    "RECON_FLOW_REQUEST_LOG",
    metadata,
    pk_id_column(),
    Column(
        "BATCH_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_INGEST_BATCH.ID", ondelete="CASCADE", name="fk_recon_flow_req_batch"),
        nullable=False,
    ),
    Column("SEQ_NO", Integer, nullable=False),
    Column("PAGE_LABEL", String(100), nullable=False),
    Column("HTTP_METHOD", String(10), nullable=False),
    Column("REQUEST_URL", String(1000), nullable=False),
    Column("REQUEST_BODY_JSON", Text, nullable=True),
    Column("HTTP_STATUS", Integer, nullable=True),
    Column("ATTEMPT_COUNT", Integer, nullable=False, default=1),
    Column("ROWS_RETURNED", Integer, nullable=False, default=0),
    Column("ELAPSED_MS", Integer, nullable=False, default=0),
    Column("STOP_REASON", String(200), nullable=True),
    Column("ERROR_MESSAGE", String(1000), nullable=True),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("EXT_ATTRS", Text, nullable=True),
    Index("ix_recon_flow_req_batch_seq", "BATCH_ID", "SEQ_NO"),
)


# ---------------------------------------------------------------------------
# Task 128 (OCR-STUDIO-01): OCR Document Studio đa chứng từ (6 bảng)
# ---------------------------------------------------------------------------

recon_ocr_doc_type = Table(
    "RECON_OCR_DOC_TYPE",
    metadata,
    pk_id_column(),
    Column("CODE", String(60), nullable=False),
    Column("NAME", String(200), nullable=False),
    Column("DESCRIPTION", String(500), nullable=True),
    Column("HEADER_SCHEMA_JSON", JsonText, nullable=False),
    Column("LINE_SCHEMA_JSON", JsonText, nullable=False),
    Column("VALIDATION_RULES_JSON", JsonText, nullable=False),
    Column("PROMPT_ADDENDUM", Text, nullable=True),
    Column("OLLAMA_EXTENSION_JSON", JsonText, nullable=True),
    Column(
        "TARGET_DATASET_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_DATASET.ID", name="fk_recon_ocr_doctype_ds"),
        nullable=True,
    ),
    Column("IS_SYSTEM", String(1), nullable=False, default="N"),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    UniqueConstraint("CODE", name="uq_recon_ocr_doctype_code"),
    CheckConstraint("IS_SYSTEM IN ('Y', 'N')", name="ck_recon_ocr_doctype_sys"),
    CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_ocr_doctype_active"),
)

recon_ocr_provider = Table(
    "RECON_OCR_PROVIDER",
    metadata,
    pk_id_column(),
    Column("CODE", String(60), nullable=False),
    Column("NAME", String(200), nullable=False),
    Column("PROVIDER_TYPE", String(30), nullable=False),
    Column("BASE_URL", String(1000), nullable=True),
    Column("MODEL_NAME", String(120), nullable=True),
    Column("EXEC_MODE", String(20), nullable=False, default="TEXT_ONLY"),
    Column("API_KEY_ENC", String(2000), nullable=True),
    Column("HEADERS_ENC", Text, nullable=True),
    Column("TIMEOUT_SEC", Integer, nullable=False, default=60),
    Column("PRIORITY", Integer, nullable=False, default=10),
    Column(
        "FALLBACK_PROVIDER_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_OCR_PROVIDER.ID", name="fk_recon_ocr_provider_fb"),
        nullable=True,
    ),
    Column("ALLOW_PRIVATE_NET", String(1), nullable=False, default="N"),
    Column("EXTRA_CONFIG_JSON", JsonText, nullable=True),
    Column("IS_DEFAULT", String(1), nullable=False, default="N"),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    UniqueConstraint("CODE", name="uq_recon_ocr_provider_code"),
    CheckConstraint(
        "PROVIDER_TYPE IN ('OFFLINE_RULE', 'OPENAI_COMPATIBLE', 'GEMINI', 'ANTHROPIC', 'OLLAMA_LOCAL')",
        name="ck_recon_ocr_provider_type",
    ),
    CheckConstraint("EXEC_MODE IN ('TEXT_ONLY', 'VISION')", name="ck_recon_ocr_provider_mode"),
    CheckConstraint("ALLOW_PRIVATE_NET IN ('Y', 'N')", name="ck_recon_ocr_provider_privnet"),
    CheckConstraint("IS_DEFAULT IN ('Y', 'N')", name="ck_recon_ocr_provider_default"),
    CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_ocr_provider_active"),
)

recon_ocr_partner_hint = Table(
    "RECON_OCR_PARTNER_HINT",
    metadata,
    pk_id_column(),
    Column(
        "DOC_TYPE_CODE",
        String(60),
        ForeignKey("RECON_OCR_DOC_TYPE.CODE", name="fk_recon_ocr_hint_doctype"),
        nullable=False,
    ),
    Column("PARTNER_KEY", String(120), nullable=False),
    Column("PARTNER_NAME", String(200), nullable=True),
    Column("HINT_TEXT", Text, nullable=False),
    Column("FEW_SHOT_JSON", JsonText, nullable=True),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    UniqueConstraint("DOC_TYPE_CODE", "PARTNER_KEY", name="uq_recon_ocr_hint_type_partner"),
    CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_ocr_hint_active"),
    Index("ix_recon_ocr_hint_doctype", "DOC_TYPE_CODE"),
)

recon_ocr_ingest_channel = Table(
    "RECON_OCR_INGEST_CHANNEL",
    metadata,
    pk_id_column(),
    Column("CODE", String(60), nullable=False),
    Column("NAME", String(200), nullable=False),
    Column("DESCRIPTION", String(500), nullable=True),
    Column("CHANNEL_TYPE", String(20), nullable=False, default="WATCH_FOLDER"),
    Column("DOC_TYPE_CODE", String(60), nullable=False, default="AUTO"),
    Column(
        "PROVIDER_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_OCR_PROVIDER.ID", name="fk_recon_ocr_channel_provider"),
        nullable=True,
    ),
    Column("WATCH_SUBPATH", String(300), nullable=True),
    Column("POLL_INTERVAL_SEC", Integer, nullable=False, default=30),
    Column("ALLOWED_EXTS_JSON", JsonText, nullable=True),
    Column("API_KEY_HASH", String(128), nullable=True),
    Column("API_KEY_ENC", String(2000), nullable=True),
    Column("MAX_FILE_MB", Integer, nullable=False, default=25),
    Column("DEDUP_MODE", String(20), nullable=False, default="SHA256"),
    Column("LAST_SCAN_AT", DateTime, nullable=True),
    Column("LAST_SCAN_STATUS", String(20), nullable=True),
    Column("LAST_ERROR", String(1000), nullable=True),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y"),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    UniqueConstraint("CODE", name="uq_recon_ocr_channel_code"),
    CheckConstraint("CHANNEL_TYPE IN ('WATCH_FOLDER', 'HTTP_API')", name="ck_recon_ocr_channel_type"),
    CheckConstraint("DEDUP_MODE IN ('SHA256', 'EXTERNAL_REF', 'NONE')", name="ck_recon_ocr_channel_dedup"),
    CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_ocr_channel_active"),
    Index("ix_recon_ocr_channel_type_active", "CHANNEL_TYPE", "IS_ACTIVE"),
)

recon_ocr_batch = Table(
    "RECON_OCR_BATCH",
    metadata,
    pk_id_column(),
    Column("BATCH_NO", String(60), nullable=False),
    Column("DOC_TYPE_CODE", String(60), nullable=False, default="AUTO"),
    Column(
        "PROVIDER_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_OCR_PROVIDER.ID", name="fk_recon_ocr_batch_provider"),
        nullable=True,
    ),
    Column(
        "CHANNEL_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_OCR_INGEST_CHANNEL.ID", name="fk_recon_ocr_batch_channel"),
        nullable=True,
    ),
    Column("SOURCE_CHANNEL", String(20), nullable=False, default="WEB_UI"),
    Column("STATUS", String(20), nullable=False, default="QUEUED"),
    Column("TOTAL_FILES", Integer, nullable=False, default=0),
    Column("DONE_FILES", Integer, nullable=False, default=0),
    Column("FAILED_FILES", Integer, nullable=False, default=0),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("FINISHED_AT", DateTime, nullable=True),
    UniqueConstraint("BATCH_NO", name="uq_recon_ocr_batch_no"),
    CheckConstraint(
        "STATUS IN ('QUEUED', 'PROCESSING', 'DONE', 'PARTIAL', 'FAILED')",
        name="ck_recon_ocr_batch_status",
    ),
    CheckConstraint(
        "SOURCE_CHANNEL IN ('WEB_UI', 'WATCH_FOLDER', 'HTTP_API')",
        name="ck_recon_ocr_batch_source_ch",
    ),
    Index("ix_recon_ocr_batch_created", "CREATED_AT"),
    Index("ix_recon_ocr_batch_channel", "CHANNEL_ID"),
    Index("ix_recon_ocr_batch_source_channel", "SOURCE_CHANNEL"),
)

recon_ocr_doc = Table(
    "RECON_OCR_DOC",
    metadata,
    pk_id_column(),
    Column(
        "BATCH_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_OCR_BATCH.ID", ondelete="CASCADE", name="fk_recon_ocr_doc_batch"),
        nullable=False,
    ),
    Column("FILE_NAME", String(260), nullable=False),
    Column("FILE_EXT", String(20), nullable=False),
    Column("FILE_SIZE_BYTES", BigInteger().with_variant(Integer, "sqlite"), nullable=False, default=0),
    Column("FILE_SHA256", String(64), nullable=True),
    Column("STORAGE_PATH", String(500), nullable=True),
    Column("SOURCE_KIND", String(20), nullable=False),
    Column("DOC_TYPE_CODE", String(60), nullable=False),
    Column("EXTRACTION_METHOD", String(40), nullable=False, default="OFFLINE_RULE"),
    Column("HEADER_JSON", JsonText, nullable=True),
    Column("RAW_OCR_JSON", JsonText, nullable=True),
    Column("VALIDATION_JSON", JsonText, nullable=True),
    Column("CONFIDENCE_SCORE", DecimalText, nullable=True),
    Column("REVIEW_STATUS", String(20), nullable=False, default="PENDING"),
    Column("REVIEW_NOTE", String(1000), nullable=True),
    Column("ERROR_MESSAGE", String(1000), nullable=True),
    Column(
        "EXPORTED_DATASET_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_DATASET.ID", name="fk_recon_ocr_doc_dataset"),
        nullable=True,
    ),
    Column("LOCKED_BY", String(100), nullable=True),
    Column("LOCKED_AT", DateTime, nullable=True),
    Column("EXTERNAL_REF_ID", String(160), nullable=True),
    Column("SOURCE_ORIGINAL_PATH", String(500), nullable=True),
    Column(
        "APPROVAL_INSTANCE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_APPROVAL_INSTANCE.ID", name="fk_recon_ocr_doc_approval_inst"),
        nullable=True,
    ),
    Column("APPROVAL_STATE", String(20), nullable=False, default="NONE"),
    Column("PURGED_AT", DateTime, nullable=True),
    Column("PURGED_BY", String(60), nullable=True),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    CheckConstraint(
        "SOURCE_KIND IN ('XML', 'PDF_TEXT', 'PDF_SCAN', 'IMAGE', 'EXCEL', 'DOCX')",
        name="ck_recon_ocr_doc_source_kind",
    ),
    CheckConstraint(
        "REVIEW_STATUS IN ('PENDING', 'AUTO_OK', 'NEEDS_REVIEW', 'APPROVED', 'REJECTED', 'FAILED')",
        name="ck_recon_ocr_doc_review_status",
    ),
    CheckConstraint(
        "APPROVAL_STATE IN ('NONE', 'IN_PROGRESS', 'SENT_BACK', 'APPROVED', 'REJECTED')",
        name="ck_recon_ocr_doc_approval_state",
    ),
    Index("ix_recon_ocr_doc_batch", "BATCH_ID"),
    Index("ix_recon_ocr_doc_status_created", "REVIEW_STATUS", "CREATED_AT"),
    Index("ix_recon_ocr_doc_type", "DOC_TYPE_CODE"),
    Index("ix_recon_ocr_doc_sha256", "FILE_SHA256"),
    Index("ix_recon_ocr_doc_ext_ref", "EXTERNAL_REF_ID"),
    Index("ix_recon_ocr_doc_approval_state", "APPROVAL_STATE"),
)

recon_ocr_line = Table(
    "RECON_OCR_LINE",
    metadata,
    pk_id_column(),
    Column(
        "DOC_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_OCR_DOC.ID", ondelete="CASCADE", name="fk_recon_ocr_line_doc"),
        nullable=False,
    ),
    Column("LINE_NO", Integer, nullable=False),
    Column("ITEM_CODE", String(120), nullable=True),
    Column("ITEM_NAME", String(500), nullable=True),
    Column("UNIT", String(60), nullable=True),
    Column("QTY_DEC", DecimalText, nullable=True),
    Column("UNIT_PRICE_DEC", DecimalText, nullable=True),
    Column("DISCOUNT_DEC", DecimalText, nullable=True),
    Column("TAX_RATE_DEC", DecimalText, nullable=True),
    Column("LINE_AMOUNT_DEC", DecimalText, nullable=True),
    Column("EXTRA_JSON", JsonText, nullable=True),
    Column("CONFIDENCE_SCORE", DecimalText, nullable=True),
    Column("NEEDS_REVIEW_YN", String(1), nullable=False, default="N"),
    CheckConstraint("NEEDS_REVIEW_YN IN ('Y', 'N')", name="ck_recon_ocr_line_review_yn"),
    Index("ix_recon_ocr_line_doc_no", "DOC_ID", "LINE_NO"),
)

# ---------------------------------------------------------------------------
# Chat nội bộ GĐ1 (Task 131 — Phương án C)
# ---------------------------------------------------------------------------

recon_chat_room = Table(
    "RECON_CHAT_ROOM",
    metadata,
    pk_id_column(),
    Column("ROOM_TYPE", String(20), nullable=False, default="DIRECT"),
    Column("DIRECT_KEY", String(60), nullable=True),
    Column("NAME", String(200), nullable=True),
    Column("DESCRIPTION", String(500), nullable=True),
    Column("CONTEXT_ENTITY", String(40), nullable=True),
    Column("CONTEXT_ID", String(80), nullable=True),
    Column("LAST_MESSAGE_ID", BigInteger().with_variant(Integer, "sqlite"), nullable=True),
    Column("LAST_MESSAGE_AT", DateTime, nullable=True),
    Column("IS_ARCHIVED", String(1), nullable=False, default="N"),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    UniqueConstraint("DIRECT_KEY", name="uq_recon_chat_room_direct_key"),
    CheckConstraint("ROOM_TYPE IN ('DIRECT', 'GROUP', 'CONTEXT')", name="ck_recon_chat_room_type"),
    CheckConstraint("IS_ARCHIVED IN ('Y', 'N')", name="ck_recon_chat_room_archived"),
    Index("ix_recon_chat_room_last_msg", "IS_ARCHIVED", "LAST_MESSAGE_AT"),
    Index("ix_recon_chat_room_context", "CONTEXT_ENTITY", "CONTEXT_ID"),
)

recon_chat_member = Table(
    "RECON_CHAT_MEMBER",
    metadata,
    pk_id_column(),
    Column(
        "ROOM_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_CHAT_ROOM.ID", ondelete="CASCADE", name="fk_recon_chat_member_room"),
        nullable=False,
    ),
    Column(
        "USER_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_USER.ID", name="fk_recon_chat_member_user"),
        nullable=False,
    ),
    Column("MEMBER_ROLE", String(20), nullable=False, default="MEMBER"),
    Column("LAST_READ_MSG_ID", BigInteger().with_variant(Integer, "sqlite"), nullable=True),
    Column("MUTED_YN", String(1), nullable=False, default="N"),
    Column("JOINED_AT", DateTime, nullable=False),
    Column("LEFT_AT", DateTime, nullable=True),
    UniqueConstraint("ROOM_ID", "USER_ID", name="uq_recon_chat_member_room_user"),
    CheckConstraint("MEMBER_ROLE IN ('OWNER', 'MEMBER')", name="ck_recon_chat_member_role"),
    CheckConstraint("MUTED_YN IN ('Y', 'N')", name="ck_recon_chat_member_muted"),
    Index("ix_recon_chat_member_user_active", "USER_ID", "LEFT_AT"),
)

recon_chat_message = Table(
    "RECON_CHAT_MESSAGE",
    metadata,
    pk_id_column(),
    Column(
        "ROOM_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_CHAT_ROOM.ID", ondelete="CASCADE", name="fk_recon_chat_msg_room"),
        nullable=False,
    ),
    Column(
        "SENDER_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_USER.ID", name="fk_recon_chat_msg_sender"),
        nullable=False,
    ),
    Column("BODY_TEXT", Text, nullable=False),
    Column(
        "REPLY_TO_MSG_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_CHAT_MESSAGE.ID", name="fk_recon_chat_msg_reply"),
        nullable=True,
    ),
    Column("MENTIONS_JSON", JsonText, nullable=True),
    Column("CONTEXT_REFS_JSON", JsonText, nullable=True),
    Column("EDITED_AT", DateTime, nullable=True),
    Column("DELETED_AT", DateTime, nullable=True),
    Column("CREATED_AT", DateTime, nullable=False),
    Index("ix_recon_chat_msg_room_id", "ROOM_ID", "ID"),
)

recon_chat_attachment = Table(
    "RECON_CHAT_ATTACHMENT",
    metadata,
    pk_id_column(),
    Column(
        "MESSAGE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_CHAT_MESSAGE.ID", ondelete="CASCADE", name="fk_recon_chat_att_msg"),
        nullable=False,
    ),
    Column(
        "ROOM_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_CHAT_ROOM.ID", ondelete="CASCADE", name="fk_recon_chat_att_room"),
        nullable=False,
    ),
    Column("FILE_NAME", String(260), nullable=False),
    Column("FILE_EXT", String(20), nullable=False),
    Column("FILE_SIZE_BYTES", BigInteger().with_variant(Integer, "sqlite"), nullable=False, default=0),
    Column("FILE_SHA256", String(64), nullable=True),
    Column("STORAGE_PATH", String(500), nullable=True),
    Column("PURGED_AT", DateTime, nullable=True),
    Column("PURGED_BY", String(60), nullable=True),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Index("ix_recon_chat_att_msg", "MESSAGE_ID"),
    Index("ix_recon_chat_att_room", "ROOM_ID"),
)

# ---------------------------------------------------------------------------
# Hệ thống Quy trình phê duyệt nhiều cấp GĐ1 (Task 132)
# ---------------------------------------------------------------------------

recon_approval_policy = Table(
    "RECON_APPROVAL_POLICY",
    metadata,
    pk_id_column(),
    Column("CODE", String(60), nullable=False),
    Column("NAME", String(200), nullable=False),
    Column("DESCRIPTION", String(1000), nullable=True),
    Column("ENTITY_TYPE", String(40), nullable=False, default="OCR_DOC"),
    Column("SCOPE_FILTER_JSON", JsonText, nullable=True),
    Column("TRIGGER_MODE", String(30), nullable=False, default="MANUAL_SUBMIT"),
    Column("CONDITION_RULES_JSON", JsonText, nullable=True),
    Column("PRIORITY", Integer, nullable=False, default=100),
    Column("MAKER_CHECKER_MODE", String(30), nullable=False, default="NO_SELF_APPROVE"),
    Column("REQUIRE_COMMENT_ON_OVERRIDE", String(1), nullable=False, default="Y"),
    Column("POST_ACTION_JSON", JsonText, nullable=True),
    Column("POLICY_VERSION", Integer, nullable=False, default=1),
    Column("IS_ACTIVE", String(1), nullable=False, default="N"),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    UniqueConstraint("CODE", name="uq_recon_approval_policy_code"),
    CheckConstraint(
        "ENTITY_TYPE IN ('OCR_DOC', 'ISSUE', 'TEMPLATE', 'DATASET_BATCH')",
        name="ck_recon_approval_policy_entity",
    ),
    CheckConstraint(
        "TRIGGER_MODE IN ('MANUAL_SUBMIT', 'AUTO_ON_CLEAN_OCR')",
        name="ck_recon_approval_policy_trigger",
    ),
    CheckConstraint(
        "MAKER_CHECKER_MODE IN ('NONE', 'NO_SELF_APPROVE', 'STRICT_FOUR_EYES')",
        name="ck_recon_approval_policy_mc",
    ),
    CheckConstraint(
        "REQUIRE_COMMENT_ON_OVERRIDE IN ('Y', 'N')",
        name="ck_recon_approval_policy_comment_yn",
    ),
    CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_approval_policy_active"),
    Index("ix_recon_approval_policy_entity_prio", "ENTITY_TYPE", "IS_ACTIVE", "PRIORITY"),
)

recon_approval_policy_step = Table(
    "RECON_APPROVAL_POLICY_STEP",
    metadata,
    pk_id_column(),
    Column(
        "POLICY_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_APPROVAL_POLICY.ID", ondelete="CASCADE", name="fk_recon_approval_step_policy"),
        nullable=False,
    ),
    Column("STEP_NO", Integer, nullable=False),
    Column("STEP_NAME", String(160), nullable=False),
    Column("APPROVER_TYPE", String(20), nullable=False, default="ROLE"),
    Column("APPROVER_REFS_JSON", JsonText, nullable=True),
    Column("APPROVAL_MODE", String(20), nullable=False, default="ANY_ONE"),
    Column("QUORUM_COUNT", Integer, nullable=True),
    Column("SKIP_CONDITION_JSON", JsonText, nullable=True),
    Column("SEND_BACK_TARGET", String(20), nullable=False, default="SUBMITTER"),
    Column("ALLOW_BULK", String(1), nullable=False, default="N", server_default="N"),
    Column("SLA_HOURS", Integer, nullable=True),
    Column("SLA_CALENDAR_MODE", String(20), nullable=False, default="WALL_CLOCK", server_default="WALL_CLOCK"),
    Column("REMIND_BEFORE_MINUTES", Integer, nullable=True),
    Column("NOTIFY_CHANNELS_JSON", Text, nullable=True),
    Column("ESCALATION_ACTION", String(30), nullable=False, default="NONE", server_default="NONE"),
    Column("ESCALATE_TO_TYPE", String(20), nullable=True),
    Column("ESCALATE_TO_REFS_JSON", Text, nullable=True),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    UniqueConstraint("POLICY_ID", "STEP_NO", name="uq_recon_approval_step_policy_no"),
    CheckConstraint("APPROVER_TYPE IN ('ROLE', 'USERS')", name="ck_recon_approval_step_type"),
    CheckConstraint("APPROVAL_MODE IN ('ANY_ONE', 'ALL', 'QUORUM')", name="ck_recon_approval_step_mode"),
    CheckConstraint(
        "SEND_BACK_TARGET IN ('SUBMITTER', 'PREVIOUS_STEP')",
        name="ck_recon_approval_step_sendback",
    ),
    CheckConstraint("ALLOW_BULK IN ('Y', 'N')", name="ck_app_step_bulk"),
    CheckConstraint("SLA_CALENDAR_MODE IN ('WALL_CLOCK', 'BUSINESS_HOURS')", name="ck_app_step_sla_cal"),
    CheckConstraint(
        "ESCALATION_ACTION IN ('NONE', 'WARN_ONLY', 'ESCALATE_TO', 'AUTO_SKIP_IF_CLEAN')",
        name="ck_app_step_esc_act",
    ),
    Index("ix_recon_approval_step_policy", "POLICY_ID", "STEP_NO"),
)

recon_approval_instance = Table(
    "RECON_APPROVAL_INSTANCE",
    metadata,
    pk_id_column(),
    Column("ENTITY_TYPE", String(40), nullable=False),
    Column("ENTITY_ID", BigInteger().with_variant(Integer, "sqlite"), nullable=False),
    Column(
        "POLICY_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_APPROVAL_POLICY.ID", name="fk_recon_approval_inst_policy"),
        nullable=False,
    ),
    Column("POLICY_CODE", String(60), nullable=False),
    Column("POLICY_VERSION", Integer, nullable=False, default=1),
    Column("POLICY_SNAPSHOT_JSON", JsonText, nullable=True),
    Column("ROUND_NO", Integer, nullable=False, default=1),
    Column("CURRENT_STEP_NO", Integer, nullable=True),
    Column("STATUS", String(20), nullable=False, default="IN_PROGRESS"),
    Column("SNAPSHOT_SHA256", String(64), nullable=False),
    Column("SUBMITTED_BY", String(60), nullable=False),
    Column("SUBMITTED_AT", DateTime, nullable=False),
    Column("COMPLETED_BY", String(60), nullable=True),
    Column("COMPLETED_AT", DateTime, nullable=True),
    Column("FINAL_NOTE", String(1000), nullable=True),
    Column("ROW_VERSION", Integer, nullable=False, default=1),
    CheckConstraint(
        "STATUS IN ('IN_PROGRESS', 'SENT_BACK', 'APPROVED', 'REJECTED', 'CANCELLED')",
        name="ck_recon_approval_inst_status",
    ),
    Index("ix_recon_approval_inst_entity", "ENTITY_TYPE", "ENTITY_ID"),
    Index("ix_recon_approval_inst_policy", "POLICY_ID"),
    Index("ix_recon_approval_inst_status", "STATUS", "SUBMITTED_AT"),
)

recon_approval_step_task = Table(
    "RECON_APPROVAL_STEP_TASK",
    metadata,
    pk_id_column(),
    Column(
        "INSTANCE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_APPROVAL_INSTANCE.ID", ondelete="CASCADE", name="fk_recon_approval_task_inst"),
        nullable=False,
    ),
    Column("ROUND_NO", Integer, nullable=False, default=1),
    Column("STEP_NO", Integer, nullable=False),
    Column("STEP_NAME", String(160), nullable=False),
    Column("ASSIGNED_TYPE", String(20), nullable=False, default="ROLE"),
    Column("ASSIGNED_REFS_JSON", JsonText, nullable=True),
    Column("APPROVAL_MODE", String(20), nullable=False, default="ANY_ONE"),
    Column("STATUS", String(20), nullable=False, default="WAITING"),
    Column("SKIP_REASON", String(500), nullable=True),
    Column("APPROVALS_JSON", JsonText, nullable=True),
    Column("ACTED_BY", String(60), nullable=True),
    Column("ACTED_AT", DateTime, nullable=True),
    Column("COMMENT_TEXT", String(1000), nullable=True),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("QUORUM_REQUIRED", Integer, nullable=True),
    Column("ALLOW_BULK", String(1), nullable=False, default="N", server_default="N"),
    Column("DUE_AT", DateTime, nullable=True),
    Column("REMINDED_AT", DateTime, nullable=True),
    Column("ESCALATED_AT", DateTime, nullable=True),
    Column("ESCALATED_TO_JSON", Text, nullable=True),
    Column(
        "DELEGATED_FROM_USER_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_USER.ID", name="fk_app_task_del_from"),
        nullable=True,
    ),
    CheckConstraint(
        "STATUS IN ('WAITING', 'PENDING', 'APPROVED', 'SKIPPED', 'SENT_BACK', 'REJECTED', 'CANCELLED')",
        name="ck_recon_approval_task_status",
    ),
    Index("ix_recon_approval_task_inst_round", "INSTANCE_ID", "ROUND_NO", "STEP_NO"),
    Index("ix_recon_approval_task_status", "STATUS"),
    Index("ix_app_task_status_due", "STATUS", "DUE_AT"),
)

recon_approval_delegation = Table(
    "RECON_APPROVAL_DELEGATION",
    metadata,
    pk_id_column(),
    Column(
        "FROM_USER_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_USER.ID", name="fk_app_del_from_user"),
        nullable=False,
    ),
    Column(
        "TO_USER_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_USER.ID", name="fk_app_del_to_user"),
        nullable=False,
    ),
    Column("ENTITY_TYPE", String(40), nullable=False, default="*", server_default="*"),
    Column(
        "POLICY_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_APPROVAL_POLICY.ID", name="fk_app_del_policy", ondelete="SET NULL"),
        nullable=True,
    ),
    Column("VALID_FROM", DateTime, nullable=False),
    Column("VALID_TO", DateTime, nullable=False),
    Column("REASON", String(500), nullable=True),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y", server_default="Y"),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=True),
    Column("UPDATED_AT", DateTime, nullable=True),
    Column("ROW_VERSION", Integer, nullable=False, default=1, server_default="1"),
    CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_app_del_active"),
    Index("ix_app_del_from_active", "FROM_USER_ID", "IS_ACTIVE", "VALID_FROM", "VALID_TO"),
    Index("ix_app_del_to_active", "TO_USER_ID", "IS_ACTIVE"),
)

recon_approval_notif_log = Table(
    "RECON_APPROVAL_NOTIF_LOG",
    metadata,
    pk_id_column(),
    Column(
        "INSTANCE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_APPROVAL_INSTANCE.ID", name="fk_app_notif_log_inst", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("ROUND_NO", Integer, nullable=False, default=1, server_default="1"),
    Column("STEP_NO", Integer, nullable=True),
    Column("EVENT_TYPE", String(60), nullable=False),
    Column("CHANNEL", String(20), nullable=False),
    Column("RECIPIENT", String(120), nullable=False),
    Column("STATUS", String(20), nullable=False),
    Column("ERROR_DETAIL", String(500), nullable=True),
    Column("SENT_AT", DateTime, nullable=False),
    CheckConstraint("CHANNEL IN ('IN_APP', 'EMAIL', 'CHAT')", name="ck_app_notif_log_chan"),
    CheckConstraint("STATUS IN ('SENT', 'FAILED', 'SKIPPED')", name="ck_app_notif_log_stat"),
    Index("ix_app_notif_log_inst_sent", "INSTANCE_ID", "SENT_AT"),
)


# ---------------------------------------------------------------------------
# Task 999: AI Engineering Playbook & Screen Knowledge Base (RECON_KB_*)
# ---------------------------------------------------------------------------

recon_kb_project = Table(
    "RECON_KB_PROJECT",
    metadata,
    pk_id_column(),
    Column("CODE", String(60), nullable=False),
    Column("NAME", String(200), nullable=False),
    Column("TECH_STACK_SUMMARY", String(300), nullable=True),
    Column("DESCRIPTION", String(1000), nullable=True),
    Column("IS_SYSTEM", String(1), nullable=False, default="N", server_default="N"),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_AT", DateTime, nullable=True),
    UniqueConstraint("CODE", name="uq_recon_kb_proj_code"),
    CheckConstraint("IS_SYSTEM IN ('Y', 'N')", name="ck_kb_proj_sys"),
)

recon_kb_item = Table(
    "RECON_KB_ITEM",
    metadata,
    pk_id_column(),
    Column("CODE", String(80), nullable=False),
    Column(
        "PROJECT_CODE",
        String(60),
        ForeignKey("RECON_KB_PROJECT.CODE", name="fk_kb_item_project"),
        nullable=False,
        default="GLOBAL",
        server_default="GLOBAL",
    ),
    Column("TITLE", String(240), nullable=False),
    Column("CATEGORY", String(40), nullable=False),
    Column("SCOPE_TIER", String(30), nullable=False),
    Column("STACK_PACK_CODE", String(60), nullable=True),
    Column("ARCHETYPE_CODE", String(60), nullable=True),
    Column("SUMMARY", String(500), nullable=True),
    Column("CONTENT_MD", Text, nullable=False),
    Column("PROMPT_CORE_MD", Text, nullable=True),
    Column("BUSINESS_PITFALLS_JSON", Text, nullable=True),
    Column("TECH_PITFALLS_JSON", Text, nullable=True),
    Column("META_JSON", Text, nullable=True),
    Column("SOURCE_REF", String(300), nullable=True),
    Column("ITEM_VERSION", Integer, nullable=False, default=1, server_default="1"),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y", server_default="Y"),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(60), nullable=True),
    Column("UPDATED_AT", DateTime, nullable=True),
    Column("ROW_VERSION", Integer, nullable=False, default=1, server_default="1"),
    UniqueConstraint("PROJECT_CODE", "CODE", name="uq_kb_item_proj_code"),
    CheckConstraint(
        "CATEGORY IN ('ARCHITECTURE', 'PRD_SPEC_ADR', 'DESIGN_SYSTEM', 'PROMPT_TEMPLATE', "
        "'AGENT_RULE', 'AGENT_SKILL', 'LESSON_LEARNED', 'QUALITY_GATE', 'SCREEN_BLUEPRINT')",
        name="ck_kb_item_cat",
    ),
    CheckConstraint(
        "SCOPE_TIER IN ('UNIVERSAL', 'STACK_PACK', 'PROJECT_LOCAL')",
        name="ck_kb_item_tier",
    ),
    CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_kb_item_active"),
    Index("ix_kb_item_cat_tier", "CATEGORY", "SCOPE_TIER"),
    Index("ix_kb_item_proj_active", "PROJECT_CODE", "IS_ACTIVE"),
)

recon_kb_item_revision = Table(
    "RECON_KB_ITEM_REVISION",
    metadata,
    pk_id_column(),
    Column(
        "ITEM_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_KB_ITEM.ID", name="fk_kb_rev_item", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("ITEM_VERSION", Integer, nullable=False),
    Column("SNAPSHOT_JSON", Text, nullable=False),
    Column("CHANGE_NOTE", String(500), nullable=True),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Index("ix_kb_rev_item_ver", "ITEM_ID", "ITEM_VERSION"),
)


# ---------------------------------------------------------------------------
# Task 1003: AI Report Analyst (Ollama Local · Chat · Test SQL · Export)
# ---------------------------------------------------------------------------

recon_ai_analyst_session = Table(
    "RECON_AI_ANALYST_SESSION",
    metadata,
    pk_id_column(),
    Column("TITLE", String(200), nullable=False),
    Column(
        "MODEL_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_MODEL.ID", name="fk_ai_analyst_sess_model", ondelete="CASCADE"),
        nullable=False,
    ),
    Column(
        "MODEL_VERSION_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_MODEL_VER.ID", name="fk_ai_analyst_sess_ver", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("OLLAMA_MODEL", String(120), nullable=False),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Index("ix_ai_analyst_sess_owner_upd", "CREATED_BY", "UPDATED_AT"),
)

recon_ai_analyst_msg = Table(
    "RECON_AI_ANALYST_MSG",
    metadata,
    pk_id_column(),
    Column(
        "SESSION_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_AI_ANALYST_SESSION.ID", name="fk_ai_analyst_msg_sess", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("ROLE", String(20), nullable=False),
    Column("CONTENT", Text, nullable=False),
    Column("INTENT_JSON", Text, nullable=True),
    Column("CHART_SPEC_JSON", Text, nullable=True),
    Column("COMPILED_SQL", Text, nullable=True),
    Column("BINDS_JSON", Text, nullable=True),
    Column("TRACE_JSON", Text, nullable=True),
    Column("ROW_COUNT", Integer, nullable=True),
    Column("DURATION_MS", Integer, nullable=True),
    Column("STATUS", String(20), nullable=False, default="OK", server_default="OK"),
    Column("ERROR_CODE", String(60), nullable=True),
    Column("ERROR_MESSAGE", String(500), nullable=True),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    CheckConstraint("ROLE IN ('USER', 'ASSISTANT')", name="ck_ai_analyst_msg_role"),
    CheckConstraint("STATUS IN ('OK', 'ERROR', 'RUNNING')", name="ck_ai_analyst_msg_status"),
    Index("ix_ai_analyst_msg_sess_at", "SESSION_ID", "CREATED_AT"),
)

recon_ai_analyst_model_cfg = Table(
    "RECON_AI_ANALYST_MODEL_CFG",
    metadata,
    Column(
        "MODEL_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_MODEL.ID", name="fk_ai_analyst_mcfg_model", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("ALLOWED_FIELD_CODES_JSON", Text, nullable=False),
    Column("SAMPLE_QUESTIONS_JSON", Text, nullable=True),
    Column("UPDATED_BY", String(60), nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
)

# Task 1012 Đợt 3: Verified Queries (few-shot intent chuẩn theo Semantic Model).
recon_ai_analyst_verified_q = Table(
    "RECON_AI_ANALYST_VERIFIED_Q",
    metadata,
    pk_id_column(),
    Column(
        "MODEL_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RPT_MODEL.ID", name="fk_ai_analyst_vq_model", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("QUESTION_PATTERN", String(500), nullable=False),
    Column("NORMALIZED_KEY", String(500), nullable=False),
    Column("INTENT_JSON", Text, nullable=False),
    Column("CHART_SPEC_JSON", Text, nullable=True),
    Column("USE_COUNT", Integer, nullable=False, default=1, server_default="1"),
    Column("IS_ACTIVE", String(1), nullable=False, default="Y", server_default="Y"),
    Column("CREATED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_ai_analyst_vq_active"),
    Index("ix_ai_analyst_vq_model_act", "MODEL_ID", "IS_ACTIVE"),
)


# ---------------------------------------------------------------------------
# Task 1004: Trung tâm Nhật ký chạy, Giám sát lỗi & Báo lỗi Toàn cục
# ---------------------------------------------------------------------------

recon_sys_event_log = Table(
    "RECON_SYS_EVENT_LOG",
    metadata,
    pk_id_column(),
    Column("EVENT_TYPE", String(30), nullable=False),
    Column("REQUEST_ID", String(32), nullable=True),
    Column("ERROR_CODE", String(64), nullable=True),
    Column("ERROR_FINGERPRINT", String(64), nullable=False),
    Column("OCCURRENCE_COUNT", Integer, nullable=False, default=1, server_default="1"),
    Column("PAGE_PATH", String(200), nullable=True),
    Column("USER_NAME", String(60), nullable=True),
    Column("SUMMARY", String(500), nullable=False),
    Column("QUESTION_TEXT", Text, nullable=True),
    Column("ANSWER_TEXT", Text, nullable=True),
    Column("DURATION_MS", Integer, nullable=True),
    Column("TRACE_JSON", Text, nullable=True),
    Column("STACKTRACE_MASKED", Text, nullable=True),
    Column(
        "AI_MSG_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_AI_ANALYST_MSG.ID", name="fk_ops_evt_ai_msg", ondelete="SET NULL"),
        nullable=True,
    ),
    Column("FIRST_SEEN_AT", DateTime, nullable=False),
    Column("LAST_SEEN_AT", DateTime, nullable=False),
    CheckConstraint(
        "EVENT_TYPE IN ('AI_RUN', 'SERVICE_ERROR', 'UI_CLIENT_ERROR', 'WORKER_ERROR')",
        name="ck_ops_evt_type",
    ),
    Index("ix_ops_evt_req_id", "REQUEST_ID"),
    Index("ix_ops_evt_fp_seen", "ERROR_FINGERPRINT", "LAST_SEEN_AT"),
    Index("ix_ops_evt_type_seen", "EVENT_TYPE", "LAST_SEEN_AT"),
)

recon_support_ticket = Table(
    "RECON_SUPPORT_TICKET",
    metadata,
    pk_id_column(),
    Column("TICKET_CODE", String(30), nullable=False),
    Column("SOURCE", String(20), nullable=False),
    Column("TICKET_KIND", String(20), nullable=False, default="BUG", server_default="BUG"),
    Column(
        "PARENT_TICKET_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_SUPPORT_TICKET.ID", name="fk_ops_tkt_parent", ondelete="SET NULL"),
        nullable=True,
    ),
    Column(
        "LINKED_EVENT_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_SYS_EVENT_LOG.ID", name="fk_ops_tkt_event", ondelete="SET NULL"),
        nullable=True,
    ),
    Column("REQUEST_ID", String(32), nullable=True),
    Column("PAGE_PATH", String(200), nullable=True),
    Column("BROWSER_INFO", String(300), nullable=True),
    Column("TEAM_CODE", String(50), nullable=True),
    Column("PRIORITY", String(10), nullable=False, default="P3", server_default="P3"),
    Column("STATUS", String(20), nullable=False, default="NEW", server_default="NEW"),
    Column("REPORTER_USERNAME", String(60), nullable=False),
    Column(
        "ASSIGNEE_USER_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_USER.ID", name="fk_ops_tkt_assignee", ondelete="SET NULL"),
        nullable=True,
    ),
    Column(
        "APPROVER_USER_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_USER.ID", name="fk_ops_tkt_approver", ondelete="SET NULL"),
        nullable=True,
    ),
    Column("START_DATE", Date, nullable=True),
    Column("DUE_DATE", Date, nullable=True),
    Column("ORIGINAL_DUE_DATE", Date, nullable=True),
    Column("PROGRESS_PCT", Integer, nullable=False, default=0, server_default="0"),
    Column("TITLE", String(200), nullable=False),
    Column("DESCRIPTION", Text, nullable=False),
    Column("ROOT_CAUSE", Text, nullable=True),
    Column("FIX_GUIDE", Text, nullable=True),
    Column("BLOCKED_REASON", Text, nullable=True),
    Column("REJECT_NOTE", Text, nullable=True),
    Column("CANCEL_REASON", Text, nullable=True),
    Column("COMPLETED_AT", DateTime, nullable=True),
    Column("ROW_VERSION", Integer, nullable=False, default=1, server_default="1"),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    UniqueConstraint("TICKET_CODE", name="uq_ops_tkt_code"),
    CheckConstraint("SOURCE IN ('USER_REPORT', 'FROM_EVENT_LOG')", name="ck_ops_tkt_source"),
    CheckConstraint("TICKET_KIND IN ('BUG', 'TASK')", name="ck_ops_tkt_kind"),
    CheckConstraint("PRIORITY IN ('P1', 'P2', 'P3', 'P4')", name="ck_ops_tkt_prio"),
    CheckConstraint(
        "STATUS IN ('NEW', 'TRIAGED', 'IN_PROGRESS', 'BLOCKED', 'PENDING_APPROVAL', 'FIXED', 'VERIFIED', 'CLOSED', 'CANCELLED')",
        name="ck_ops_tkt_status",
    ),
    CheckConstraint("PARENT_TICKET_ID IS NULL OR PARENT_TICKET_ID <> ID", name="ck_ops_tkt_parent_self"),
    CheckConstraint("DUE_DATE IS NULL OR START_DATE IS NULL OR DUE_DATE >= START_DATE", name="ck_ops_tkt_dates"),
    CheckConstraint("PROGRESS_PCT >= 0 AND PROGRESS_PCT <= 100", name="ck_ops_tkt_prog"),
    Index("ix_ops_tkt_status_prio", "STATUS", "PRIORITY"),
    Index("ix_ops_tkt_reporter", "REPORTER_USERNAME", "UPDATED_AT"),
    Index("ix_ops_tkt_parent", "PARENT_TICKET_ID"),
    Index("ix_ops_tkt_approver", "APPROVER_USER_ID"),
    Index("ix_ops_tkt_due", "DUE_DATE"),
)

recon_support_comment = Table(
    "RECON_SUPPORT_COMMENT",
    metadata,
    pk_id_column(),
    Column(
        "TICKET_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_SUPPORT_TICKET.ID", name="fk_ops_cmt_tkt", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("AUTHOR_USERNAME", String(60), nullable=False),
    Column("BODY", Text, nullable=False),
    Column("REPLY_TO_COMMENT_ID", BigInteger().with_variant(Integer, "sqlite"), nullable=True),
    Column("ATTACHMENT_ID", BigInteger().with_variant(Integer, "sqlite"), nullable=True),
    Column("IS_DELETED", String(1), nullable=False, server_default="N"),
    Column("CREATED_AT", DateTime, nullable=False),
    Index("ix_ops_cmt_tkt_at", "TICKET_ID", "CREATED_AT"),
)

recon_support_attachment = Table(
    "RECON_SUPPORT_ATTACHMENT",
    metadata,
    pk_id_column(),
    Column(
        "TICKET_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_SUPPORT_TICKET.ID", name="fk_ops_att_tkt", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("FILE_NAME", String(255), nullable=False),
    Column("MIME_TYPE", String(80), nullable=False),
    Column("SIZE_BYTES", Integer, nullable=False),
    Column("STORAGE_PATH", String(500), nullable=False),
    Column("UPLOADED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Index("ix_ops_att_tkt", "TICKET_ID"),
)

recon_support_collab = Table(
    "RECON_SUPPORT_COLLAB",
    metadata,
    pk_id_column(),
    Column(
        "TICKET_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_SUPPORT_TICKET.ID", name="fk_ops_clb_tkt", ondelete="CASCADE"),
        nullable=False,
    ),
    Column(
        "USER_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_USER.ID", name="fk_ops_clb_usr", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("ADDED_BY", String(60), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    UniqueConstraint("TICKET_ID", "USER_ID", name="uq_ops_collab_tkt_user"),
    Index("ix_ops_clb_usr", "USER_ID"),
)

recon_support_checklist = Table(
    "RECON_SUPPORT_CHECKLIST",
    metadata,
    pk_id_column(),
    Column(
        "TICKET_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_SUPPORT_TICKET.ID", name="fk_ops_chk_tkt", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("TITLE", String(300), nullable=False),
    Column("IS_DONE", String(1), nullable=False, default="N", server_default="N"),
    Column("SORT_ORDER", Integer, nullable=False, default=0, server_default="0"),
    Column("DONE_BY", String(60), nullable=True),
    Column("DONE_AT", DateTime, nullable=True),
    Column("CREATED_AT", DateTime, nullable=False),
    CheckConstraint("IS_DONE IN ('Y', 'N')", name="ck_ops_chk_done"),
    Index("ix_ops_chk_tkt", "TICKET_ID"),
)

recon_support_ext_req = Table(
    "RECON_SUPPORT_EXT_REQ",
    metadata,
    pk_id_column(),
    Column(
        "TICKET_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_SUPPORT_TICKET.ID", name="fk_ops_ext_tkt", ondelete="CASCADE"),
        nullable=False,
    ),
    Column(
        "REQUESTER_USER_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_USER.ID", name="fk_ops_ext_req_u"),
        nullable=False,
    ),
    Column(
        "APPROVER_USER_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_USER.ID", name="fk_ops_ext_app_u"),
        nullable=False,
    ),
    Column("OLD_DUE_DATE", Date, nullable=False),
    Column("REQUESTED_DUE_DATE", Date, nullable=False),
    Column("REASON", Text, nullable=False),
    Column("STATUS", String(20), nullable=False, default="PENDING", server_default="PENDING"),
    Column("REVIEW_NOTE", Text, nullable=True),
    Column("REVIEWED_BY", String(60), nullable=True),
    Column("REVIEWED_AT", DateTime, nullable=True),
    Column("CREATED_AT", DateTime, nullable=False),
    CheckConstraint("REQUESTED_DUE_DATE > OLD_DUE_DATE", name="ck_ops_ext_dates"),
    CheckConstraint("STATUS IN ('PENDING', 'APPROVED', 'REJECTED', 'VOID')", name="ck_ops_ext_status"),
    Index("ix_ops_ext_tkt_st", "TICKET_ID", "STATUS"),
)

recon_support_event = Table(
    "RECON_SUPPORT_EVENT",
    metadata,
    pk_id_column(),
    Column(
        "TICKET_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_SUPPORT_TICKET.ID", name="fk_ops_evt_tkt", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("ACTOR_USERNAME", String(60), nullable=False),
    Column("EVENT_CODE", String(50), nullable=False),
    Column("DETAIL_JSON", Text, nullable=True),
    Column("CREATED_AT", DateTime, nullable=False),
    Index("ix_ops_evt_tkt_at", "TICKET_ID", "CREATED_AT"),
)


# ---------------------------------------------------------------------------
# Task 1014: Async Message Relay (FastAPI Sidecar + Worker)
# ---------------------------------------------------------------------------

recon_relay_route = Table(
    "RECON_RELAY_ROUTE",
    metadata,
    pk_id_column(),
    Column("CODE", String(64), nullable=False),
    Column("NAME", String(200), nullable=False),
    Column("DESCRIPTION", Text, nullable=True),
    Column("IS_ACTIVE", String(1), nullable=False, default="N", server_default="N"),
    Column("IS_MOCK_ROUTE", String(1), nullable=False, default="N", server_default="N"),
    Column("A_AUTH_MODE", String(24), nullable=False, default="HMAC_SHA256", server_default="HMAC_SHA256"),
    Column("A_SECRET_ENC", Text, nullable=True),
    Column(
        "A_SIGNATURE_HEADER",
        String(80),
        nullable=False,
        default="X-ReconHub-Signature",
        server_default="X-ReconHub-Signature",
    ),
    Column(
        "A_TIMESTAMP_HEADER",
        String(80),
        nullable=False,
        default="X-ReconHub-Timestamp",
        server_default="X-ReconHub-Timestamp",
    ),
    Column("MAX_PAYLOAD_BYTES", Integer, nullable=False, default=5242880, server_default="5242880"),
    Column(
        "B_CONNECTOR_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_API_CONNECTOR.ID", ondelete="SET NULL", name="fk_relay_rt_b_conn"),
        nullable=True,
    ),
    Column("B_TARGET_URL", String(500), nullable=False),
    Column("B_HTTP_METHOD", String(10), nullable=False, default="POST", server_default="POST"),
    Column("B_AUTH_TYPE", String(24), nullable=False, default="NONE", server_default="NONE"),
    Column("B_AUTH_CONFIG_ENC", Text, nullable=True),
    Column("B_CUSTOM_HEADERS_ENC", Text, nullable=True),
    Column("B_TIMEOUT_SEC", Integer, nullable=False, default=15, server_default="15"),
    Column("B_ACK_REF_PATH", String(120), nullable=True),
    Column("B_CALLBACK_EMBED_MODE", String(16), nullable=False, default="JSON_BODY", server_default="JSON_BODY"),
    Column("B_CALLBACK_URL_KEY", String(120), nullable=False, default="callback.url", server_default="callback.url"),
    Column(
        "B_CALLBACK_TOKEN_KEY",
        String(120),
        nullable=False,
        default="callback.token",
        server_default="callback.token",
    ),
    Column(
        "B_CORRELATION_KEY",
        String(120),
        nullable=False,
        default="callback.correlation_id",
        server_default="callback.correlation_id",
    ),
    Column("B_CALLBACK_AUTH_MODE", String(24), nullable=False, default="TOKEN_ONLY", server_default="TOKEN_ONLY"),
    Column("B_CALLBACK_SECRET_ENC", Text, nullable=True),
    Column("B_WAIT_TIMEOUT_SEC", Integer, nullable=False, default=300, server_default="300"),
    Column(
        "B_LATE_CALLBACK_POLICY",
        String(24),
        nullable=False,
        default="ACCEPT_AND_DELIVER",
        server_default="ACCEPT_AND_DELIVER",
    ),
    Column("A_TO_B_PAYLOAD_MODE", String(24), nullable=False, default="PASSTHROUGH", server_default="PASSTHROUGH"),
    Column("A_TO_B_PAYLOAD_TPL", Text, nullable=True),
    Column("B_TO_A_PAYLOAD_MODE", String(24), nullable=False, default="PASSTHROUGH", server_default="PASSTHROUGH"),
    Column("B_TO_A_PAYLOAD_TPL", Text, nullable=True),
    Column("A_PUSH_ENABLED", String(1), nullable=False, default="Y", server_default="Y"),
    Column("A_CALLBACK_URL", String(500), nullable=True),
    Column("A_REPLY_URL_ALLOWLIST", Text, nullable=True),
    Column("A_PUSH_AUTH_TYPE", String(24), nullable=False, default="NONE", server_default="NONE"),
    Column("A_PUSH_AUTH_CONFIG_ENC", Text, nullable=True),
    Column("A_PUSH_SECRET_ENC", Text, nullable=True),
    Column("A_PUSH_TIMEOUT_SEC", Integer, nullable=False, default=15, server_default="15"),
    Column("ALLOW_PRIVATE_NET", String(1), nullable=False, default="N", server_default="N"),
    Column("MAX_RETRIES", Integer, nullable=False, default=5, server_default="5"),
    Column("A_HEALTH_URL", String(500), nullable=True),
    Column("B_HEALTH_URL", String(500), nullable=True),
    Column("HB_INTERVAL_SEC", Integer, nullable=False, default=60, server_default="60"),
    Column("CB_FAIL_THRESHOLD", Integer, nullable=False, default=3, server_default="3"),
    Column("CB_OPEN_SECONDS", Integer, nullable=False, default=60, server_default="60"),
    Column("RETENTION_WARN_DAYS", Integer, nullable=False, default=30, server_default="30"),
    Column("ROW_VERSION", Integer, nullable=False, default=1, server_default="1"),
    Column("CREATED_BY", String(80), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(80), nullable=True),
    Column("UPDATED_AT", DateTime, nullable=True),
    UniqueConstraint("CODE", name="uq_relay_route_code"),
    CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_relay_rt_active"),
    CheckConstraint("IS_MOCK_ROUTE IN ('Y', 'N')", name="ck_relay_rt_mock"),
    CheckConstraint("A_PUSH_ENABLED IN ('Y', 'N')", name="ck_relay_rt_push"),
    CheckConstraint("ALLOW_PRIVATE_NET IN ('Y', 'N')", name="ck_relay_rt_priv"),
    Index("ix_relay_rt_active", "IS_ACTIVE"),
)

recon_relay_message = Table(
    "RECON_RELAY_MESSAGE",
    metadata,
    pk_id_column(),
    Column(
        "ROUTE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RELAY_ROUTE.ID", ondelete="CASCADE", name="fk_relay_msg_route"),
        nullable=False,
    ),
    Column("CORRELATION_ID", String(64), nullable=False),
    Column("IDEMPOTENCY_KEY", String(128), nullable=False),
    Column("EXTERNAL_REF", String(128), nullable=True),
    Column("OVERALL_STATUS", String(32), nullable=False, default="ACCEPTED", server_default="ACCEPTED"),
    Column("B_STATUS", String(32), nullable=False, default="PENDING_SEND", server_default="PENDING_SEND"),
    Column("A_PUSH_STATUS", String(32), nullable=False, default="NOT_READY", server_default="NOT_READY"),
    Column("CALLBACK_TOKEN_HASH", String(64), nullable=True),
    Column("CALLBACK_TOKEN_USED_AT", DateTime, nullable=True),
    Column("CALLBACK_TOKEN_EXP_AT", DateTime, nullable=True),
    Column("B_ACK_REF", String(128), nullable=True),
    Column("B_ACK_AT", DateTime, nullable=True),
    Column("B_DEADLINE_AT", DateTime, nullable=True),
    Column("B_CALLBACK_AT", DateTime, nullable=True),
    Column("REPLY_TO_URL", String(500), nullable=True),
    Column("REQ_PAYLOAD_TEXT", Text, nullable=True),
    Column("REQ_STORAGE_PATH", String(500), nullable=True),
    Column("REQ_PAYLOAD_SHA256", String(64), nullable=True),
    Column("REQ_PAYLOAD_BYTES", Integer, nullable=False, default=0, server_default="0"),
    Column("REQ_HEADERS_JSON", Text, nullable=True),
    Column("RES_PAYLOAD_TEXT", Text, nullable=True),
    Column("RES_STORAGE_PATH", String(500), nullable=True),
    Column("RES_PAYLOAD_SHA256", String(64), nullable=True),
    Column("RES_PAYLOAD_BYTES", Integer, nullable=False, default=0, server_default="0"),
    Column("PAYLOAD_PURGED_AT", DateTime, nullable=True),
    Column("PAYLOAD_PURGED_BY", String(80), nullable=True),
    Column("B_ATTEMPT_COUNT", Integer, nullable=False, default=0, server_default="0"),
    Column("A_PUSH_ATTEMPT_COUNT", Integer, nullable=False, default=0, server_default="0"),
    Column("A_PULL_COUNT", Integer, nullable=False, default=0, server_default="0"),
    Column("A_LAST_PULL_AT", DateTime, nullable=True),
    Column("NEXT_RETRY_AT", DateTime, nullable=True),
    Column("LOCKED_BY", String(80), nullable=True),
    Column("LOCKED_AT", DateTime, nullable=True),
    Column("LAST_ERROR_CODE", String(64), nullable=True),
    Column("LAST_ERROR_MSG", String(1000), nullable=True),
    Column("ROW_VERSION", Integer, nullable=False, default=1, server_default="1"),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_AT", DateTime, nullable=False),
    Column("COMPLETED_AT", DateTime, nullable=True),
    UniqueConstraint("CORRELATION_ID", name="uq_relay_msg_corr"),
    UniqueConstraint("ROUTE_ID", "IDEMPOTENCY_KEY", name="uq_relay_msg_idem"),
    Index("ix_relay_msg_rt_created", "ROUTE_ID", "CREATED_AT"),
    Index("ix_relay_msg_b_queue", "B_STATUS", "NEXT_RETRY_AT"),
    Index("ix_relay_msg_a_queue", "A_PUSH_STATUS", "NEXT_RETRY_AT"),
    Index("ix_relay_msg_deadline", "B_STATUS", "B_DEADLINE_AT"),
    Index("ix_relay_msg_overall", "OVERALL_STATUS", "CREATED_AT"),
)

recon_relay_hop_log = Table(
    "RECON_RELAY_HOP_LOG",
    metadata,
    pk_id_column(),
    Column(
        "MESSAGE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RELAY_MESSAGE.ID", ondelete="CASCADE", name="fk_relay_hop_msg"),
        nullable=False,
    ),
    Column("HOP_TYPE", String(24), nullable=False),
    Column("HOP_STATUS", String(24), nullable=False),
    Column("HTTP_STATUS", Integer, nullable=True),
    Column("LATENCY_MS", Integer, nullable=True),
    Column("TARGET_URL", String(500), nullable=True),
    Column("REQ_HEADERS_JSON", Text, nullable=True),
    Column("REQ_SNIPPET", Text, nullable=True),
    Column("RES_HEADERS_JSON", Text, nullable=True),
    Column("RES_SNIPPET", Text, nullable=True),
    Column("ERROR_CODE", String(64), nullable=True),
    Column("ERROR_MESSAGE", String(1000), nullable=True),
    Column("ACTOR", String(80), nullable=True),
    Column("CREATED_AT", DateTime, nullable=False),
    Index("ix_relay_hop_msg_time", "MESSAGE_ID", "CREATED_AT"),
)

recon_relay_health_log = Table(
    "RECON_RELAY_HEALTH_LOG",
    metadata,
    pk_id_column(),
    Column(
        "ROUTE_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_RELAY_ROUTE.ID", ondelete="CASCADE", name="fk_relay_hlth_rt"),
        nullable=False,
    ),
    Column("TARGET_SIDE", String(8), nullable=False),
    Column("HEALTH_STATUS", String(16), nullable=False),
    Column("CB_STATE", String(16), nullable=False, default="CLOSED", server_default="CLOSED"),
    Column("HTTP_STATUS", Integer, nullable=True),
    Column("LATENCY_MS", Integer, nullable=True),
    Column("CONSECUTIVE_FAILS", Integer, nullable=False, default=0, server_default="0"),
    Column("CB_OPEN_UNTIL", DateTime, nullable=True),
    Column("ERROR_MESSAGE", String(500), nullable=True),
    Column("CHECKED_AT", DateTime, nullable=False),
    CheckConstraint("TARGET_SIDE IN ('A', 'B')", name="ck_relay_hlth_side"),
    Index("ix_relay_hlth_rt_side_ts", "ROUTE_ID", "TARGET_SIDE", "CHECKED_AT"),
)


# ---------------------------------------------------------------------------
# Task 1015: Động cơ Inbound Data API Cấu hình hóa (RECON_INBOUND_API*)
# ---------------------------------------------------------------------------

recon_inbound_api = Table(
    "RECON_INBOUND_API",
    metadata,
    pk_id_column(),
    Column("CODE", String(64), nullable=False),
    Column("NAME", String(200), nullable=False),
    Column("DESCRIPTION", Text, nullable=True),
    Column("IS_ACTIVE", String(1), nullable=False, default="N", server_default="N"),
    Column("EXECUTION_MODE", String(16), nullable=False, default="SYNC", server_default="SYNC"),
    Column(
        "ALLOWED_METHODS",
        String(40),
        nullable=False,
        default="POST,PUT,DELETE",
        server_default="POST,PUT,DELETE",
    ),
    Column(
        "AUTH_TYPE",
        String(32),
        nullable=False,
        default="HMAC_SHA256",
        server_default="HMAC_SHA256",
    ),
    Column("SECRET_ENC", Text, nullable=True),
    Column(
        "SIGNATURE_HEADER",
        String(80),
        nullable=False,
        default="X-ReconHub-Signature",
        server_default="X-ReconHub-Signature",
    ),
    Column(
        "TIMESTAMP_HEADER",
        String(80),
        nullable=False,
        default="X-ReconHub-Timestamp",
        server_default="X-ReconHub-Timestamp",
    ),
    Column(
        "API_KEY_HEADER",
        String(80),
        nullable=False,
        default="X-API-Key",
        server_default="X-API-Key",
    ),
    Column("OAUTH_CLIENT_ID", String(120), nullable=True),
    Column("OAUTH_TOKEN_TTL_SEC", Integer, nullable=False, default=3600, server_default="3600"),
    Column("OAUTH_SCOPE", String(200), nullable=True),
    Column("MAX_PAYLOAD_BYTES", Integer, nullable=False, default=5242880, server_default="5242880"),
    Column("ACTION_MODE_CONFIG_JSON", Text, nullable=True),
    Column(
        "DELETE_POLICY",
        String(16),
        nullable=False,
        default="SOFT_DELETE",
        server_default="SOFT_DELETE",
    ),
    Column("EVENT_VERSION_COL", String(64), nullable=True),
    Column("VALIDATION_RULES_JSON", Text, nullable=True),
    Column("ASYNC_VALIDATE_ON_INGEST", String(1), nullable=False, default="Y", server_default="Y"),
    Column("POST_ACTION_CONFIG_JSON", Text, nullable=True),
    Column("MAX_RETRIES", Integer, nullable=False, default=3, server_default="3"),
    Column("RETENTION_WARN_DAYS", Integer, nullable=False, default=30, server_default="30"),
    Column("ROW_VERSION", Integer, nullable=False, default=1, server_default="1"),
    Column("CREATED_BY", String(80), nullable=False),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_BY", String(80), nullable=True),
    Column("UPDATED_AT", DateTime, nullable=True),
    UniqueConstraint("CODE", name="uq_inb_api_code"),
    CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_inb_api_active"),
    CheckConstraint("EXECUTION_MODE IN ('SYNC', 'ASYNC')", name="ck_inb_api_exec"),
    CheckConstraint(
        "AUTH_TYPE IN ('HMAC_SHA256', 'BEARER_TOKEN', 'API_KEY', 'OAUTH2_CLIENT_CREDENTIALS')",
        name="ck_inb_api_auth",
    ),
    CheckConstraint("DELETE_POLICY IN ('SOFT_DELETE', 'HARD_DELETE')", name="ck_inb_api_delpol"),
    CheckConstraint("ASYNC_VALIDATE_ON_INGEST IN ('Y', 'N')", name="ck_inb_api_aval"),
    Index("ix_inb_api_active", "IS_ACTIVE"),
    Index("ix_inb_api_oauth_cid", "OAUTH_CLIENT_ID", unique=True),
)

recon_inbound_api_target = Table(
    "RECON_INBOUND_API_TARGET",
    metadata,
    pk_id_column(),
    Column(
        "API_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_INBOUND_API.ID", ondelete="CASCADE", name="fk_inb_tgt_api"),
        nullable=False,
    ),
    Column("STEP_ORDER", Integer, nullable=False, default=1, server_default="1"),
    Column("TARGET_NAME", String(120), nullable=False),
    Column(
        "TARGET_DATASET_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_DATASET.ID", name="fk_inb_tgt_ds"),
        nullable=False,
    ),
    Column("RECORDS_PATH", String(200), nullable=False, default="$", server_default="$"),
    Column("PARENT_KEY_INHERIT_JSON", Text, nullable=True),
    Column(
        "WRITE_ACTION_DEFAULT",
        String(24),
        nullable=False,
        default="UPSERT",
        server_default="UPSERT",
    ),
    Column("DELETE_POLICY_OVERRIDE", String(16), nullable=True),
    Column("BUSINESS_KEY_COLS_JSON", Text, nullable=True),
    Column("PARENT_KEY_COLS_JSON", Text, nullable=True),
    Column("FIELD_MAPPING_JSON", Text, nullable=False),
    Column("EVENT_VERSION_SOURCE", String(120), nullable=True),
    Column("DEDUP_POLICY", String(20), nullable=False, default="LAST_WINS", server_default="LAST_WINS"),
    Column("IS_ENABLED", String(1), nullable=False, default="Y", server_default="Y"),
    Column("CREATED_AT", DateTime, nullable=False),
    Column("UPDATED_AT", DateTime, nullable=True),
    UniqueConstraint("API_ID", "STEP_ORDER", name="uq_inb_tgt_order"),
    CheckConstraint(
        "WRITE_ACTION_DEFAULT IN ('INSERT', 'UPDATE', 'UPSERT', 'DELETE', 'ACTION_DRIVEN', 'REPLACE_BY_PARENT_KEY')",
        name="ck_inb_tgt_action",
    ),
    CheckConstraint(
        "DELETE_POLICY_OVERRIDE IS NULL OR DELETE_POLICY_OVERRIDE IN ('SOFT_DELETE', 'HARD_DELETE')",
        name="ck_inb_tgt_delpol",
    ),
    CheckConstraint("DEDUP_POLICY IN ('LAST_WINS', 'REJECT_DUPLICATE')", name="ck_inb_tgt_dedup"),
    CheckConstraint("IS_ENABLED IN ('Y', 'N')", name="ck_inb_tgt_en"),
    Index("ix_inb_tgt_api", "API_ID", "STEP_ORDER"),
    Index("ix_inb_tgt_ds", "TARGET_DATASET_ID"),
)

recon_inbound_api_log = Table(
    "RECON_INBOUND_API_LOG",
    metadata,
    pk_id_column(),
    Column(
        "API_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_INBOUND_API.ID", ondelete="CASCADE", name="fk_inb_log_api"),
        nullable=False,
    ),
    Column("IDEMPOTENCY_KEY", String(128), nullable=False),
    Column("HTTP_METHOD", String(10), nullable=False),
    Column("EXECUTION_MODE", String(16), nullable=False),
    Column("STATUS", String(24), nullable=False),
    Column("HTTP_STATUS", Integer, nullable=True),
    Column("CLIENT_IP", String(64), nullable=True),
    Column("HEADERS_REDACTED_JSON", Text, nullable=True),
    Column("PAYLOAD_SHA256", String(64), nullable=False),
    Column("PAYLOAD_BYTES", Integer, nullable=False, default=0, server_default="0"),
    Column("PAYLOAD_TEXT", Text, nullable=True),
    Column("STORAGE_PATH", String(500), nullable=True),
    Column(
        "BATCH_ID",
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("RECON_INGEST_BATCH.ID", ondelete="SET NULL", name="fk_inb_log_batch"),
        nullable=True,
    ),
    Column("ROWS_RECEIVED", Integer, nullable=False, default=0, server_default="0"),
    Column("ROWS_INSERTED", Integer, nullable=False, default=0, server_default="0"),
    Column("ROWS_UPDATED", Integer, nullable=False, default=0, server_default="0"),
    Column("ROWS_DELETED", Integer, nullable=False, default=0, server_default="0"),
    Column("ROWS_SKIPPED_STALE", Integer, nullable=False, default=0, server_default="0"),
    Column("TARGET_SUMMARY_JSON", Text, nullable=True),
    Column("VALIDATION_ERRORS_JSON", Text, nullable=True),
    Column("ERROR_CODE", String(64), nullable=True),
    Column("ERROR_MESSAGE", String(1000), nullable=True),
    Column("RETRY_COUNT", Integer, nullable=False, default=0, server_default="0"),
    Column("NEXT_RETRY_AT", DateTime, nullable=True),
    Column("LOCKED_BY", String(80), nullable=True),
    Column("LOCKED_AT", DateTime, nullable=True),
    Column("DURATION_MS", Integer, nullable=True),
    Column("ROW_VERSION", Integer, nullable=False, default=1, server_default="1"),
    Column("RECEIVED_AT", DateTime, nullable=False),
    Column("PROCESSED_AT", DateTime, nullable=True),
    Column("CREATED_BY", String(80), nullable=True),
    UniqueConstraint("API_ID", "IDEMPOTENCY_KEY", name="uq_inb_log_idemp"),
    CheckConstraint(
        "STATUS IN ('ACCEPTED', 'PROCESSING', 'VALIDATED', 'APPLIED', 'VALIDATION_FAILED', 'FAILED', 'DLQ')",
        name="ck_inb_log_status",
    ),
    Index("ix_inb_log_api_recv", "API_ID", "RECEIVED_AT"),
    Index("ix_inb_log_queue", "STATUS", "NEXT_RETRY_AT"),
    Index("ix_inb_log_status", "STATUS", "RECEIVED_AT"),
)
