"""Event Schema Registry for Mail Template Studio.

Ủy quyền trực tiếp về nguồn sự thật hợp đồng sự kiện `app.schemas.mail_events`
và giữ nguyên 100% chữ ký hàm/lớp public để tương thích ngược.
Module hàm thuần (pure engine), không phụ thuộc vào database hay UI.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any

from app.schemas.mail_events import (
    MailEventContract,
    list_mail_event_contracts,
)

# Regex bắt token biến dạng {{ variable }} hoặc {{ nested.property }}
TOKEN_REGEX = re.compile(r"\{\{\s*([\w.]+)\s*\}\}")


@dataclass(frozen=True)
class EventVariable:
    key: str
    label: str
    data_type: str  # "string", "integer", "number", "array", "link_token"
    category: str  # "actor", "source", "summary", "collection", "links", "system"
    description: str = ""
    example_value: Any = None


@dataclass(frozen=True)
class EventDefinition:
    code: str
    menu_code: str
    label: str
    description: str
    variables: list[EventVariable] = field(default_factory=list)
    scenarios: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def allowed_keys(self) -> set[str]:
        keys: set[str] = set()
        for v in self.variables:
            keys.add(v.key)
            if "." in v.key:
                keys.add(v.key.split(".", 1)[1])
        return keys


def _contract_to_definition(contract: MailEventContract) -> EventDefinition:
    """Chuyển đổi MailEventContract sang EventDefinition tương thích V1."""
    return EventDefinition(
        code=contract.code,
        menu_code=contract.menu_code,
        label=contract.label,
        description=contract.description,
        variables=[
            EventVariable(
                key=tok.key,
                label=tok.label,
                data_type=tok.data_type,
                category=tok.category,
                description=tok.description,
                example_value=tok.example_value,
            )
            for tok in contract.tokens
        ],
        scenarios=copy.deepcopy(contract.scenarios),
    )


# Registry ánh xạ mã sự kiện -> EventDefinition nạp trực tiếp từ app.schemas.mail_events
EVENT_REGISTRY: dict[str, EventDefinition] = {
    contract.code: _contract_to_definition(contract)
    for contract in list_mail_event_contracts()
}

# Các hằng số sự kiện tương thích ngược
EVENT_BATCH_RUN = EVENT_REGISTRY["BATCH_RUN_COMPLETED"]
EVENT_REPORT_EXPORT = EVENT_REGISTRY["REPORT_EXPORT_COMPLETED"]
EVENT_TEMPLATE_LIST = EVENT_REGISTRY["TEMPLATE_LIST_EXPORT"]
EVENT_USER_LIST = EVENT_REGISTRY["USER_LIST_EXPORT"]
EVENT_USER_CREATED = EVENT_REGISTRY["USER_CREATED"]
EVENT_PASSWORD_RESET = EVENT_REGISTRY["PASSWORD_RESET"]
EVENT_GENERAL_EXPORT = EVENT_REGISTRY["GENERAL_EXPORT"]


def get_event_definition(event_code: str) -> EventDefinition | None:
    """Lấy metadata của một sự kiện theo mã."""
    return EVENT_REGISTRY.get(event_code)


def list_event_definitions() -> list[EventDefinition]:
    """Danh sách tất cả các sự kiện nghiệp vụ được hỗ trợ."""
    return list(EVENT_REGISTRY.values())


def get_allowed_variable_keys(event_code: str) -> set[str]:
    """Tập hợp tất cả các key biến hợp lệ của một sự kiện."""
    event = get_event_definition(event_code)
    if not event:
        return set()
    return event.allowed_keys


def get_sample_payload(event_code: str, scenario: str = "success") -> dict[str, Any]:
    """Lấy dữ liệu mẫu cho Live Preview theo sự kiện và scenario (success/error/empty)."""
    event = get_event_definition(event_code)
    if not event:
        return {}
    if scenario in event.scenarios:
        return copy.deepcopy(event.scenarios[scenario])
    return copy.deepcopy(event.scenarios.get("success", {}))


def extract_variable_keys(text: str) -> list[str]:
    """Trích xuất tất cả các token dạng {{ variable }} từ chuỗi."""
    if not text:
        return []
    return [m.group(1).strip() for m in TOKEN_REGEX.finditer(text)]


def validate_text_variables(text: str, event_code: str) -> list[str]:
    """Kiểm tra xem chuỗi có chứa biến nào không thuộc schema của event không.

    Trả về danh sách các biến vi phạm.
    """
    allowed = get_allowed_variable_keys(event_code)
    used = extract_variable_keys(text)
    invalid = [k for k in used if k not in allowed]
    return list(dict.fromkeys(invalid))
