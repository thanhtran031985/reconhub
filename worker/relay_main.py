"""Điểm khởi chạy tiến trình độc lập cho RelayWorker (`python -m worker.relay_main`)."""

from __future__ import annotations

import signal
import threading
from typing import Any

import structlog

from worker.relay_runner import RelayWorker

logger = structlog.get_logger("relay_worker")


def main() -> None:
    stop_event = threading.Event()

    def signal_handler(signum: int, frame: Any) -> None:
        _ = frame
        logger.info("RelayWorker nhận tín hiệu dừng tiến trình", signum=signum)
        stop_event.set()

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    if hasattr(signal, "SIGBREAK"):
        # Hỗ trợ Ctrl+Break trên Windows
        signal.signal(signal.SIGBREAK, signal_handler)

    relay_worker = RelayWorker()
    worker_thread = threading.Thread(
        target=relay_worker.run,
        args=(stop_event,),
        name="relay-worker-main",
        daemon=True,
    )
    worker_thread.start()

    try:
        while not stop_event.is_set():
            stop_event.wait(timeout=1.0)
    except KeyboardInterrupt:
        logger.info("RelayWorker bắt được KeyboardInterrupt, đang dừng...")
        stop_event.set()

    worker_thread.join()


if __name__ == "__main__":
    main()
