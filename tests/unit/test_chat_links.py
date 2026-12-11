"""Unit tests for safe link rendering in chat.js and styling in custom.css."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CHAT_JS_PATH = REPO_ROOT / "app" / "ui" / "assets" / "chat.js"
CUSTOM_CSS_PATH = REPO_ROOT / "app" / "ui" / "assets" / "custom.css"


def _require_node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required to test chat.js link parsing")
    return node


def _run_append_text_with_safe_links(cases: list[str]) -> list[list[dict[str, object]]]:
    node = _require_node()
    js_script = r"""
const path = require("path");

function makeNode(tagName) {
  return {
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    className: "",
    href: "",
    target: "",
    rel: "",
    textContent: "",
    children: [],
    appendChild(child) {
      this.children.push(child);
      return child;
    },
  };
}

global.window = {
  addEventListener() {},
  removeEventListener() {},
};
global.document = {
  body: null,
  addEventListener() {},
  removeEventListener() {},
  getElementById() { return null; },
  createElement(tag) { return makeNode(tag); },
  createTextNode(text) {
    return { nodeType: 3, textContent: String(text) };
  },
};
global.MutationObserver = function () {
  return { observe() {}, disconnect() {} };
};

const { appendTextWithSafeLinks } = require(process.argv[1]);
const inputs = JSON.parse(process.argv[2]);

function serialize(node) {
  if (node.nodeType === 3) {
    return { type: "text", text: node.textContent };
  }
  return {
    type: "el",
    tag: node.tagName.toLowerCase(),
    className: node.className,
    href: node.href,
    target: node.target,
    rel: node.rel,
    text: node.textContent,
  };
}

const results = inputs.map((text) => {
  const container = makeNode("div");
  appendTextWithSafeLinks(container, text);
  return container.children.map(serialize);
});

process.stdout.write(JSON.stringify(results));
"""
    proc = subprocess.run(
        [node, "-e", js_script, str(CHAT_JS_PATH), json.dumps(cases)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return json.loads(proc.stdout)


def test_chat_js_syntax_and_no_innerhtml() -> None:
    """chat.js passes node --check and never uses innerHTML."""
    node = _require_node()
    proc = subprocess.run(
        [node, "--check", str(CHAT_JS_PATH)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 0, proc.stderr
    src = CHAT_JS_PATH.read_text(encoding="utf-8")
    assert "innerHTML" not in src


def test_safe_links_internal_and_external() -> None:
    """Internal paths open in same tab; http/https links open in new tab with rel."""
    cases = [
        "/ocr-documents?doc_id=12",
        "Xem /approval-workflows, rồi mở (/ocr-documents?doc_id=12).",
        "[/chat]",
        "Tham khảo https://example.com/docs?a=1&b=2.",
        "http://intranet.local/status!",
        "Dòng 1\n/ocr-documents?doc_id=5\nhttps://example.org",
    ]
    results = _run_append_text_with_safe_links(cases)

    # 1. Pure internal path
    assert results[0] == [
        {
            "type": "el",
            "tag": "a",
            "className": "chat-msg-link",
            "href": "/ocr-documents?doc_id=12",
            "target": "",
            "rel": "",
            "text": "/ocr-documents?doc_id=12",
        }
    ]

    # 2. Internal paths with punctuation & parens
    assert results[1] == [
        {"type": "text", "text": "Xem "},
        {
            "type": "el",
            "tag": "a",
            "className": "chat-msg-link",
            "href": "/approval-workflows",
            "target": "",
            "rel": "",
            "text": "/approval-workflows",
        },
        {"type": "text", "text": ", rồi mở ("},
        {
            "type": "el",
            "tag": "a",
            "className": "chat-msg-link",
            "href": "/ocr-documents?doc_id=12",
            "target": "",
            "rel": "",
            "text": "/ocr-documents?doc_id=12",
        },
        {"type": "text", "text": ")."},
    ]

    # 3. Internal path in square brackets
    assert results[2] == [
        {"type": "text", "text": "["},
        {
            "type": "el",
            "tag": "a",
            "className": "chat-msg-link",
            "href": "/chat",
            "target": "",
            "rel": "",
            "text": "/chat",
        },
        {"type": "text", "text": "]"},
    ]

    # 4. HTTPS URL with trailing period
    assert results[3] == [
        {"type": "text", "text": "Tham khảo "},
        {
            "type": "el",
            "tag": "a",
            "className": "chat-msg-link",
            "href": "https://example.com/docs?a=1&b=2",
            "target": "_blank",
            "rel": "noopener noreferrer",
            "text": "https://example.com/docs?a=1&b=2",
        },
        {"type": "text", "text": "."},
    ]

    # 5. HTTP URL with trailing exclamation mark
    assert results[4] == [
        {
            "type": "el",
            "tag": "a",
            "className": "chat-msg-link",
            "href": "http://intranet.local/status",
            "target": "_blank",
            "rel": "noopener noreferrer",
            "text": "http://intranet.local/status",
        },
        {"type": "text", "text": "!"},
    ]

    # 6. Multiline text
    links_in_multiline = [n for n in results[5] if n["type"] == "el"]
    assert [n["href"] for n in links_in_multiline] == [
        "/ocr-documents?doc_id=5",
        "https://example.org",
    ]


@pytest.mark.parametrize(
    "payload",
    [
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "vbscript:msgbox(1)",
        "//evil.com",
        "//evil.com/phish",
        "///evil.com",
        "10/12/2026",
        "/",
        "/.",
        "https://.",
    ],
)
def test_unsafe_or_non_links_are_not_rendered_as_anchors(payload: str) -> None:
    """Dangerous schemes, protocol-relative URLs, and bare tokens stay plain text."""
    results = _run_append_text_with_safe_links([payload])
    nodes = results[0]
    assert all(n["type"] == "text" for n in nodes), f"Unexpected anchor for {payload!r}: {nodes}"
    assert "".join(str(n["text"]) for n in nodes) == payload


def test_chat_msg_link_css_uses_tokens() -> None:
    """custom.css defines .chat-msg-link using design tokens without hex or !important."""
    css = CUSTOM_CSS_PATH.read_text(encoding="utf-8")
    start = css.find(".chat-msg-link {")
    assert start != -1
    end = css.find("}", start)
    block = css[start:end]
    assert "var(--primary)" in block
    assert "#" not in block
    assert "!important" not in block
