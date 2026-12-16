#!/usr/bin/env python3
"""Chạy Dash web server và Worker nền song song trong môi trường dev.

Dừng đồng thời cả hai tiến trình khi nhận Ctrl+C.
"""

from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time

from app.core.config import get_settings

if sys.platform == "win32" and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Chạy ReconHub Dev Server và các worker nền.")
    parser.add_argument(
        "--with-relay",
        action="store_true",
        help="Khởi chạy kèm FastAPI Relay API (:8060) và Relay Worker.",
    )
    parser.add_argument(
        "--mock-b",
        action="store_true",
        help="Bật chế độ Mock System B/A nội bộ (tự bật kèm --with-relay, chỉ dùng môi trường dev/test).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    settings = get_settings()
    start_relay = bool(args.with_relay or args.mock_b or settings.RECON_DEV_START_RELAY)
    enable_mock_b = bool(args.mock_b or settings.RECON_RELAY_ENABLE_MOCK_B)

    banner = (
        "=== Khởi chạy ReconHub Dev Server (Dash + Worker + Relay API + Relay Worker) ==="
        if start_relay
        else "=== Khởi chạy ReconHub Dev Server (Dash + Worker) ==="
    )
    print(banner)

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if args.mock_b:
        env["RECON_RELAY_ENABLE_MOCK_B"] = "true"

    managed_procs: list[tuple[subprocess.Popen[bytes], str]] = []

    # Khởi chạy Dash
    web_proc = subprocess.Popen(
        [sys.executable, "-m", "app.ui.app"],
        env=env,
    )
    managed_procs.append((web_proc, "Dash server"))
    print(f"-> Dash server khởi động tại http://127.0.0.1:{settings.DASH_PORT} (PID: {web_proc.pid})")

    # Khởi chạy Worker
    worker_proc = subprocess.Popen(
        [sys.executable, "-m", "worker"],
        env=env,
    )
    managed_procs.append((worker_proc, "Worker"))
    print(f"-> Worker khởi động (PID: {worker_proc.pid})")

    if start_relay:
        relay_host = (settings.RECON_RELAY_API_HOST or "127.0.0.1").strip() or "127.0.0.1"
        relay_port = str(settings.RECON_RELAY_API_PORT or 8060)
        relay_api_proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "relay_api.main:app",
                "--host",
                relay_host,
                "--port",
                relay_port,
            ],
            env=env,
        )
        managed_procs.append((relay_api_proc, "Relay API"))
        mock_note = " [Mock System B: BẬT]" if enable_mock_b else ""
        print(
            f"-> Relay API khởi động tại http://{relay_host}:{relay_port}/docs{mock_note} "
            f"(PID: {relay_api_proc.pid})"
        )

        relay_worker_proc = subprocess.Popen(
            [sys.executable, "-m", "worker.relay_main"],
            env=env,
        )
        managed_procs.append((relay_worker_proc, "Relay Worker"))
        print(f"-> Relay Worker khởi động (PID: {relay_worker_proc.pid})")

    def shutdown(signum: int | None = None, frame: object = None) -> None:
        _ = (signum, frame)
        print("\n=== Đang dừng các dịch vụ dev... ===")
        for proc, _name in managed_procs:
            if proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
        # Chờ tiến trình kết thúc
        for proc, _name in managed_procs:
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        print("=== Đã dừng toàn bộ dịch vụ dev ===")
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, shutdown)

    try:
        while True:
            time.sleep(1)
            # Nếu 1 trong các tiến trình chết, thông báo và dừng toàn bộ
            for proc, name in managed_procs:
                if proc.poll() is not None:
                    print(f"{name} đã kết thúc đột ngột.")
                    shutdown()
    except KeyboardInterrupt:
        shutdown()


if __name__ == "__main__":
    main()
