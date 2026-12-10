"""Unit tests cho app/engine/chat_rules.py (Task 131 Bước 2)."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.engine.chat_rules import (
    ChatRuleError,
    build_direct_key,
    format_sse_event,
    resolve_confined_chat_path,
    sanitize_chat_filename,
    validate_chat_attachment,
)


def test_build_direct_key_canonical_and_blocks_self() -> None:
    assert build_direct_key(10, 3) == "3:10"
    assert build_direct_key(3, 10) == "3:10"
    with pytest.raises(ChatRuleError):
        build_direct_key(5, 5)
    with pytest.raises(ChatRuleError):
        build_direct_key(0, 5)


@pytest.mark.parametrize(
    "bad_name",
    [
        "virus.exe",
        "script.BAT",
        "payload.ps1",
        "xss.html",
        "vector.svg",
        "shell.sh",
        "app.js",
        "invoice.pdf.exe",
        "no_extension",
        "",
    ],
)
def test_validate_chat_attachment_blocks_dangerous_extensions(bad_name: str) -> None:
    with pytest.raises(ChatRuleError):
        validate_chat_attachment(bad_name, 1024, max_mb=20)


def test_validate_chat_attachment_accepts_safe_and_enforces_size() -> None:
    assert validate_chat_attachment("hoa_don_12.pdf", 2048, max_mb=20) == ".pdf"
    assert validate_chat_attachment("bao_cao.XLSX", 5000, max_mb=20) == ".xlsx"
    with pytest.raises(ChatRuleError):
        validate_chat_attachment("empty.pdf", 0, max_mb=20)
    with pytest.raises(ChatRuleError):
        validate_chat_attachment("huge.pdf", 21 * 1024 * 1024, max_mb=20)


def test_sanitize_and_resolve_confined_chat_path(tmp_path: Path) -> None:
    safe = sanitize_chat_filename("../../báo cáo tháng 12!.xlsx", index=1)
    assert "/" not in safe and "\\" not in safe and ".." not in safe
    assert safe.endswith(".xlsx")

    target = resolve_confined_chat_path(tmp_path, 7, safe)
    assert target.is_relative_to((tmp_path / "chat" / "room_7").resolve())

    with pytest.raises(ChatRuleError):
        resolve_confined_chat_path(tmp_path, 7, "../room_8/secret.pdf")


def test_format_sse_event() -> None:
    wire = format_sse_event("message.created", {"room_id": 1, "text": "Xin chào"}, event_id="42")
    assert wire.startswith("id: 42\nevent: message.created\ndata: ")
    assert '"text":"Xin chào"' in wire
    assert wire.endswith("\n\n")
