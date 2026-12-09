"""Test tích hợp tùy chọn với máy chủ Ollama Local thật (Task 129).

Mặc định tự skip nếu chưa đặt biến môi trường ``OLLAMA_LIVE_TEST_URL``
(ví dụ ``OLLAMA_LIVE_TEST_URL=http://127.0.0.1:11434``).
"""

from __future__ import annotations

import os

import pytest

from app.engine.ollama_client import OllamaRuntimeClient

pytestmark = pytest.mark.ollama


def test_ollama_live_version_and_tags() -> None:
    live_url = (os.environ.get("OLLAMA_LIVE_TEST_URL") or "").strip()
    if not live_url:
        pytest.skip("Chưa cấu hình OLLAMA_LIVE_TEST_URL — bỏ qua test tích hợp Ollama live.")

    client = OllamaRuntimeClient(live_url, allow_private_net=True, local_privacy_mode=True)
    version = client.get_version()
    assert version and version != "unknown"
    models = client.list_installed_models()
    assert isinstance(models, list)
