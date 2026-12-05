"""Shared background heartbeat thread helper for recon and export workers."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime

from app.core.time import utc_now_naive


def start_heartbeat_thread(
    stop_ev: threading.Event,
    beat_fn: Callable[[datetime], None],
    *,
    interval_seconds: float = 3.0,
) -> threading.Thread:
    """Start a daemon thread invoking beat_fn(utc_now_naive()) until stop_ev is set."""

    def _worker() -> None:
        while not stop_ev.wait(timeout=interval_seconds):
            beat_fn(utc_now_naive())

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    return thread
