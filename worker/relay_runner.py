"""Worker nền xử lý hàng đợi Trung chuyển Message API bất đồng bộ (Task 1014)."""

from __future__ import annotations

import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from typing import Any

import httpx
import structlog
from sqlalchemy import Engine

from app.core.config import get_settings
from app.core.logging import setup_logging
from app.core.time import utc_now_naive
from app.db.dialect import get_dialect
from app.db.engine import get_db_engine
from app.services.inbound_api import process_inbound_api_log
from app.services.relay_heartbeat import get_open_circuit_route_ids_both, probe_due_routes
from app.services.relay_message import (
    deliver_message_to_b,
    deliver_push_to_a,
    scan_b_timeouts,
)
from app.services.worker_health import write_worker_heartbeat

logger = structlog.get_logger("relay_worker")


class RelayWorker:
    """Worker nền độc lập xử lý gửi B, đẩy kết quả về A, quét SLA timeout và Heartbeat."""

    def __init__(
        self,
        poll_interval: float | None = None,
        *,
        engine: Engine | None = None,
        max_workers: int | None = None,
        worker_id: str | None = None,
        http_client: httpx.Client | None = None,
        enable_heartbeat_probe: bool = True,
        stale_lock_minutes: int | None = None,
    ) -> None:
        settings = get_settings()
        self.poll_interval = (
            float(poll_interval)
            if poll_interval is not None
            else float(settings.RECON_RELAY_POLL_SECONDS)
        )
        self.max_workers = max(
            1,
            int(max_workers if max_workers is not None else settings.RECON_RELAY_MAX_WORKERS),
        )
        self.stale_lock_minutes = max(
            1,
            int(
                stale_lock_minutes
                if stale_lock_minutes is not None
                else settings.RECON_RELAY_STALE_LOCK_MINUTES
            ),
        )
        self.engine = engine if engine is not None else get_db_engine()
        self.dialect = get_dialect(self.engine)
        self.worker_id = worker_id or f"relay-worker-{int(time.time())}"
        self._owns_http_client = http_client is None
        self.http_client: httpx.Client = (
            http_client if http_client is not None else httpx.Client(follow_redirects=False)
        )
        self.enable_heartbeat_probe = bool(enable_heartbeat_probe)

    def close(self) -> None:
        """Đóng httpx.Client dùng chung khi RelayWorker tự khởi tạo."""
        if self._owns_http_client:
            self.http_client.close()

    def _run_send_b_safe(self, message_id: int, *, now: datetime | None = None) -> None:
        try:
            deliver_message_to_b(
                self.engine,
                message_id,
                worker_id=self.worker_id,
                now=now,
                client=self.http_client,
            )
        except Exception as exc:  # noqa: BLE001 - lỗi 1 thông điệp không được làm chết worker
            logger.error(
                "Lỗi không mong muốn khi gửi thông điệp Relay sang Hệ thống B",
                message_id=message_id,
                worker_id=self.worker_id,
                error=str(exc),
            )

    def _run_push_a_safe(self, message_id: int, *, now: datetime | None = None) -> None:
        try:
            deliver_push_to_a(
                self.engine,
                message_id,
                worker_id=self.worker_id,
                now=now,
                client=self.http_client,
            )
        except Exception as exc:  # noqa: BLE001 - lỗi 1 thông điệp không được làm chết worker
            logger.error(
                "Lỗi không mong muốn khi đẩy kết quả Relay về Hệ thống A",
                message_id=message_id,
                worker_id=self.worker_id,
                error=str(exc),
            )

    def _run_inbound_api_safe(self, log_id: int, *, now: datetime | None = None) -> None:
        try:
            process_inbound_api_log(
                self.engine,
                log_id,
                worker_id=self.worker_id,
                now=now,
            )
        except Exception as exc:  # noqa: BLE001 - lỗi 1 log không được làm chết worker
            logger.error(
                "Lỗi không mong muốn khi xử lý bản ghi ASYNC Inbound Data API",
                log_id=log_id,
                worker_id=self.worker_id,
                error=str(exc),
            )

    def run_once(self, *, now: datetime | None = None) -> dict[str, int]:
        """Thực thi 1 chu kỳ Relay: heartbeat -> recover stale -> timeouts -> probe -> claim & deliver."""
        eff_now = now if now is not None else utc_now_naive()
        rec_total = 0
        timeouts = 0
        probed = 0

        # 1. Ghi nhịp tim WORKER_HEARTBEAT_RELAY
        try:
            write_worker_heartbeat(self.engine, self.worker_id, "relay", now=eff_now)
        except Exception as exc:  # noqa: BLE001 - nhịp tim là phụ
            logger.warn("Không ghi được nhịp tim RelayWorker", worker_id=self.worker_id, error=str(exc))

        # 2. Phục hồi các khóa SENDING bị treo quá hạn stale_lock_minutes
        try:
            stale_before = eff_now - timedelta(minutes=self.stale_lock_minutes)
            rec = self.dialect.recover_stale_relay_locks(stale_before, now=eff_now)
            rec_inb = self.dialect.recover_stale_inbound_api_locks(stale_before, now=eff_now)
            rec_total = int(rec.get("send_b_recovered", 0)) + int(rec.get("push_a_recovered", 0)) + int(rec_inb)
            if rec_total > 0:
                logger.warn(
                    "Đã phục hồi các thông điệp Relay bị treo khóa",
                    worker_id=self.worker_id,
                    send_b_recovered=rec.get("send_b_recovered", 0),
                    push_a_recovered=rec.get("push_a_recovered", 0),
                )
        except Exception as exc:  # noqa: BLE001
            logger.warn("Lỗi phục hồi khóa treo Relay", worker_id=self.worker_id, error=str(exc))

        # 3. Quét quá hạn SLA chờ Callback từ Hệ thống B
        try:
            timeouts = int(scan_b_timeouts(self.engine, now=eff_now))
        except Exception as exc:  # noqa: BLE001
            logger.warn("Lỗi quét quá hạn chờ Callback từ Hệ thống B", worker_id=self.worker_id, error=str(exc))

        # 4. Kiểm tra Heartbeat định kỳ cho các tuyến đến hạn
        if self.enable_heartbeat_probe:
            try:
                probe_res = probe_due_routes(self.engine, now=eff_now, client=self.http_client)
                probed = int(probe_res.get("probed", 0))
            except Exception as exc:  # noqa: BLE001
                logger.warn("Lỗi chu kỳ Heartbeat Probe Relay", worker_id=self.worker_id, error=str(exc))

        # 5. Đọc danh sách tuyến đang mở Circuit Breaker (1 truy vấn cho cả A và B)
        open_b: list[int] = []
        open_a: list[int] = []
        try:
            open_a_set, open_b_set = get_open_circuit_route_ids_both(self.engine, now=eff_now)
            open_a = list(open_a_set)
            open_b = list(open_b_set)
        except Exception as exc:  # noqa: BLE001
            logger.warn("Lỗi đọc trạng thái Circuit Breaker Relay", worker_id=self.worker_id, error=str(exc))

        # 6. Nhận nguyên tử tối đa max_workers thông điệp gửi B và tối đa max_workers thông điệp đẩy A
        send_b_ids: list[int] = []
        push_a_ids: list[int] = []
        try:
            for _ in range(self.max_workers):
                mid = self.dialect.claim_next_relay_send_b(
                    self.worker_id,
                    now=eff_now,
                    exclude_route_ids=open_b,
                )
                if mid is None:
                    break
                send_b_ids.append(mid)
        except Exception as exc:  # noqa: BLE001
            logger.warn("Lỗi nhận thông điệp PENDING_SEND từ hàng đợi", worker_id=self.worker_id, error=str(exc))

        try:
            for _ in range(self.max_workers):
                mid = self.dialect.claim_next_relay_push_a(
                    self.worker_id,
                    now=eff_now,
                    exclude_route_ids=open_a,
                )
                if mid is None:
                    break
                push_a_ids.append(mid)
        except Exception as exc:  # noqa: BLE001
            logger.warn("Lỗi nhận thông điệp PENDING_PUSH từ hàng đợi", worker_id=self.worker_id, error=str(exc))

        inbound_api_ids: list[int] = []
        try:
            for _ in range(self.max_workers):
                lid = self.dialect.claim_next_inbound_api_log(self.worker_id, now=eff_now)
                if lid is None:
                    break
                inbound_api_ids.append(lid)
        except Exception as exc:  # noqa: BLE001
            logger.warn("Lỗi nhận bản ghi ASYNC Inbound Data API từ hàng đợi", worker_id=self.worker_id, error=str(exc))

        # 7. Thực thi song song bằng ThreadPoolExecutor, cô lập ngoại lệ từng thông điệp
        if send_b_ids or push_a_ids or inbound_api_ids:
            with ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="relay-io") as pool:
                futures: list[Future[Any]] = []
                for mid in send_b_ids:
                    futures.append(pool.submit(self._run_send_b_safe, mid, now=now))
                for mid in push_a_ids:
                    futures.append(pool.submit(self._run_push_a_safe, mid, now=now))
                for lid in inbound_api_ids:
                    futures.append(pool.submit(self._run_inbound_api_safe, lid, now=now))
                for fut in as_completed(futures):
                    try:
                        fut.result()
                    except Exception as exc:  # noqa: BLE001
                        logger.error("Lỗi ngoại lệ tầng pool RelayWorker", worker_id=self.worker_id, error=str(exc))

        # 8. Làm mới nhịp tim WORKER_HEARTBEAT_RELAY sau khi hoàn tất probe & delivery batch
        if probed > 0 or send_b_ids or push_a_ids or inbound_api_ids:
            try:
                refresh_ts = now if now is not None else utc_now_naive()
                write_worker_heartbeat(self.engine, self.worker_id, "relay", now=refresh_ts)
            except Exception as exc:  # noqa: BLE001
                logger.warn("Không làm mới được nhịp tim RelayWorker", worker_id=self.worker_id, error=str(exc))

        return {
            "sent_b": len(send_b_ids),
            "pushed_a": len(push_a_ids),
            "inbound_api_processed": len(inbound_api_ids),
            "timeouts": timeouts,
            "recovered": rec_total,
            "probed": probed,
        }

    def run(self, stop_event: threading.Event | None = None) -> None:
        """Vòng lặp chính của RelayWorker."""
        setup_logging()
        logger.info(
            "RelayWorker khởi động",
            worker_id=self.worker_id,
            poll_interval=self.poll_interval,
            max_workers=self.max_workers,
        )

        try:
            while stop_event is None or not stop_event.is_set():
                try:
                    self.run_once()
                except Exception as exc:  # noqa: BLE001
                    logger.error(
                        "Lỗi không mong muốn trong vòng lặp RelayWorker",
                        worker_id=self.worker_id,
                        error=str(exc),
                    )

                if stop_event is not None:
                    if stop_event.wait(timeout=self.poll_interval):
                        break
                else:
                    time.sleep(self.poll_interval)
        finally:
            self.close()

        logger.info("RelayWorker đã dừng sạch sẽ", worker_id=self.worker_id)
