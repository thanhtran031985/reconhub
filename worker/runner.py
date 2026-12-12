from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import select

from app.core.config import get_settings
from app.core.logging import setup_logging
from app.core.time import utc_now_naive
from app.db.dialect import get_dialect
from app.db.engine import get_db_engine
from app.db.metadata import recon_run, recon_run_queue
from app.services.approval_workflow import process_due_approval_slas
from app.services.integration_flow import claim_and_run_due_flows
from app.services.notification import notify_for_run
from app.services.ocr_ingest import poll_due_watch_folders
from app.services.ocr_studio import process_pending_ocr_docs
from app.services.ops_incident import process_due_bug_slas
from app.services.run_executor import execute_run
from app.services.telegram_notify import notify_telegram_for_run
from app.services.webhook_inbound import process_pending_webhook_inbox
from app.services.webhook_outbound import deliver_pending_outbox
from app.services.worker_health import write_worker_heartbeat
from worker.heartbeat import start_heartbeat_thread

logger = structlog.get_logger("worker")


class ReconWorker:
    """Worker xử lý hàng đợi RECON_RUN_QUEUE."""

    def __init__(self, poll_interval: float | None = None, *, engine: Any | None = None) -> None:
        settings = get_settings()
        self.poll_interval = poll_interval if poll_interval is not None else float(settings.WORKER_POLL_SECONDS)
        self.engine = engine if engine is not None else get_db_engine()
        self.dialect = get_dialect(self.engine)
        self.worker_id = f"worker-{int(time.time())}"

    def reset_stale_jobs(self, timeout_seconds: int = 300) -> int:
        """Kiểm tra và phục hồi/hủy các job bị treo khi worker trước đó bị ngắt đột ngột."""
        now = utc_now_naive()
        threshold = now - timedelta(seconds=timeout_seconds)

        with self.engine.begin() as conn:
            stmt = select(recon_run_queue.c.RUN_ID).where(
                recon_run_queue.c.STATUS == "PROCESSING",
                (recon_run_queue.c.HEARTBEAT_AT < threshold)
                | (recon_run_queue.c.HEARTBEAT_AT.is_(None) & (recon_run_queue.c.LOCKED_AT < threshold)),
            )
            stale_run_ids = [int(r[0]) for r in conn.execute(stmt).fetchall()]

            if stale_run_ids:
                for r_id in stale_run_ids:
                    logger.warn("Phát hiện job bị treo quá hạn, chuyển sang ERROR", run_id=r_id)
                conn.execute(
                    recon_run_queue.update().where(recon_run_queue.c.RUN_ID.in_(stale_run_ids)).values(STATUS="ERROR")
                )
                conn.execute(
                    recon_run.update()
                    .where(recon_run.c.ID.in_(stale_run_ids))
                    .values(
                        STATUS="FAILED",
                        STAGE="ERROR",
                        ERROR_CODE="INTERNAL_ERROR",
                        ERROR_MSG="Worker bị ngắt đột ngột, job bị treo.",
                        FINISHED_AT=now,
                    )
                )
        reset_count = len(stale_run_ids)

        # Run con của batch bị treo -> đồng bộ trạng thái batch (mục FAILED,
        # batch có thể kết thúc PARTIAL). Lỗi đồng bộ không chặn reset.
        if stale_run_ids:
            try:
                from app.services.batch_run import sync_batch_status

                with self.engine.connect() as conn:
                    batch_ids = [
                        int(r[0])
                        for r in conn.execute(
                            select(recon_run.c.BATCH_RUN_ID).where(
                                recon_run.c.ID.in_(stale_run_ids),
                                recon_run.c.BATCH_RUN_ID.is_not(None),
                            )
                        ).fetchall()
                    ]
                for batch_id in sorted(set(batch_ids)):
                    sync_batch_status(self.engine, batch_id)
            except Exception as exc:  # noqa: BLE001 - đồng bộ batch là phụ
                logger.warn("Không đồng bộ được trạng thái batch sau khi reset job treo", error=str(exc))
            # Task 78: báo chủ run bị treo (mỗi run chỉ reset 1 lần nên không spam).
            for r_id in stale_run_ids:
                notify_for_run(
                    self.engine,
                    r_id,
                    "RUN_FAILED",
                    f"Run đối soát #{r_id} lỗi",
                    "Worker bị ngắt đột ngột, job bị treo.",
                )
                # Task 94: báo thêm qua Telegram cho chủ run (kênh riêng, không raise).
                notify_telegram_for_run(self.engine, r_id, "RUN_FAILED")

        return reset_count

    def _start_heartbeat(self, run_id: int, stop_ev: threading.Event) -> threading.Thread:
        """Tạo thread gửi tín hiệu nhịp tim định kỳ trong lúc job đang chạy."""

        def _beat(now: datetime) -> None:
            try:
                with self.engine.begin() as conn:
                    conn.execute(
                        recon_run_queue.update().where(recon_run_queue.c.RUN_ID == run_id).values(HEARTBEAT_AT=now)
                    )
            except Exception as exc:
                logger.warn("Không thể cập nhật heartbeat job", run_id=run_id, error=str(exc))

        return start_heartbeat_thread(stop_ev, _beat, interval_seconds=3.0)

    def poll_once(self) -> bool:
        """Kiểm tra và nhận 1 job từ hàng đợi nếu có."""
        try:
            job_id = self.dialect.claim_next_queued_job(locked_by=self.worker_id)
            if job_id is not None:
                logger.info("Nhận job từ hàng đợi", run_id=job_id, worker_id=self.worker_id)
                stop_hb = threading.Event()
                hb_thread = self._start_heartbeat(job_id, stop_hb)
                try:
                    execute_run(job_id)
                finally:
                    stop_hb.set()
                    hb_thread.join(timeout=1.0)
                return True
        except Exception as exc:
            logger.error("Lỗi khi kiểm tra hoặc thực thi job từ hàng đợi", error=str(exc))
        return False

    def run_integration_cycle(
        self,
        *,
        allow_loopback_for_test: bool = False,
        opener: Any | None = None,
        resolver: Any | None = None,
    ) -> dict[str, int]:
        """Thực thi an toàn 1 chu kỳ tích hợp: Cron Flows -> Inbound Webhook Inbox -> Outbound Webhook Outbox."""
        flows_run = 0
        inbox_processed = 0
        ocr_watch_queued = 0
        ocr_processed = 0
        outbox_stats: dict[str, int] = {"claimed": 0, "delivered": 0, "retried": 0, "dead_letter": 0}
        approval_sla_stats: dict[str, int] = {"scanned": 0, "reminded": 0, "escalated": 0, "auto_skipped": 0}
        bug_sla_stats: dict[str, int] = {"scanned": 0, "reminded": 0, "overdue": 0}

        try:
            flows_run = int(
                claim_and_run_due_flows(
                    self.worker_id,
                    allow_loopback_for_test=allow_loopback_for_test,
                    opener=opener,
                    resolver=resolver,
                    engine=self.engine,
                )
            )
        except Exception as exc:  # noqa: BLE001
            logger.warn("Lỗi chu kỳ lập lịch Cron Integration Flow", error=str(exc))

        try:
            inbox_processed = int(
                process_pending_webhook_inbox(
                    worker_id=self.worker_id,
                    engine=self.engine,
                )
            )
        except Exception as exc:  # noqa: BLE001
            logger.warn("Lỗi chu kỳ xử lý hàng đợi Inbound Webhook Inbox", error=str(exc))

        try:
            res_ob = deliver_pending_outbox(
                allow_loopback_for_test=allow_loopback_for_test,
                opener=opener,
                resolver=resolver,
                engine=self.engine,
            )
            if isinstance(res_ob, dict):
                outbox_stats.update({k: int(v) for k, v in res_ob.items()})
        except Exception as exc:  # noqa: BLE001
            logger.warn("Lỗi chu kỳ gửi hàng đợi Outbound Webhook Outbox", error=str(exc))

        try:
            ocr_watch_queued = int(
                poll_due_watch_folders(
                    worker_id=self.worker_id,
                    engine=self.engine,
                )
            )
        except Exception as exc:  # noqa: BLE001
            logger.warn("Lỗi chu kỳ quét thư mục Watch Folder OCR", error=str(exc))

        try:
            ocr_processed = int(
                process_pending_ocr_docs(
                    worker_id=self.worker_id,
                    engine=self.engine,
                )
            )
        except Exception as exc:  # noqa: BLE001
            logger.warn("Lỗi chu kỳ xử lý hàng đợi OCR Document Studio", error=str(exc))

        try:
            res_sla = process_due_approval_slas(
                self.worker_id,
                engine=self.engine,
            )
            if isinstance(res_sla, dict):
                approval_sla_stats.update({k: int(v) for k, v in res_sla.items()})
        except Exception as exc:  # noqa: BLE001
            logger.warn("Lỗi chu kỳ quét SLA và leo thang quy trình phê duyệt", error=str(exc))

        try:
            res_bug_sla = process_due_bug_slas(
                self.worker_id,
                engine=self.engine,
            )
            if isinstance(res_bug_sla, dict):
                bug_sla_stats.update({k: int(v) for k, v in res_bug_sla.items()})
        except Exception as exc:  # noqa: BLE001
            logger.warn("Lỗi chu kỳ quét nhắc hạn SLA Bug", error=str(exc))

        return {
            "flows_run": flows_run,
            "inbox_processed": inbox_processed,
            "ocr_watch_queued": ocr_watch_queued,
            "ocr_processed": ocr_processed,
            "outbox_claimed": outbox_stats["claimed"],
            "outbox_delivered": outbox_stats["delivered"],
            "outbox_retried": outbox_stats["retried"],
            "outbox_dead_letter": outbox_stats["dead_letter"],
            "approval_sla_reminded": approval_sla_stats["reminded"],
            "approval_sla_escalated": approval_sla_stats["escalated"],
            "bug_sla_reminded": bug_sla_stats["reminded"],
            "bug_sla_overdue": bug_sla_stats["overdue"],
        }

    def run(self, stop_event: threading.Event | None = None) -> None:
        """Vòng lặp chính của worker."""
        setup_logging()
        logger.info("Worker khởi động", worker_id=self.worker_id, poll_interval=self.poll_interval)

        heartbeat_counter = 0
        while stop_event is None or not stop_event.is_set():
            # Task 62: nhịp tim worker — ghi mỗi vòng poll để dashboard
            # biết worker còn sống; lỗi ghi không được làm chết worker.
            try:
                write_worker_heartbeat(self.engine, self.worker_id, "recon")
            except Exception as exc:  # noqa: BLE001 - nhịp tim là phụ
                logger.warn("Không ghi được nhịp tim worker", error=str(exc))
            self.reset_stale_jobs()
            self.run_integration_cycle()
            if self.poll_once():
                self.run_integration_cycle()

            heartbeat_counter += 1
            if heartbeat_counter >= 5:
                logger.info("Heartbeat worker hoạt động", worker_id=self.worker_id)
                heartbeat_counter = 0

            # Chờ poll_interval hoặc thức dậy ngay khi stop_event được set
            if stop_event is not None:
                if stop_event.wait(timeout=self.poll_interval):
                    break
            else:
                time.sleep(self.poll_interval)

        logger.info("Worker đã dừng sạch sẽ", worker_id=self.worker_id)
