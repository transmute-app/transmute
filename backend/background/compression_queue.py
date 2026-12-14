"""Claim compression jobs and supervise an isolated process for each attempt."""
from __future__ import annotations

from contextlib import closing
import logging
import threading
import time

from core import get_settings
from db import (
    CompressionDB,
    CompressionJobDB,
    CompressionRelationsDB,
    DefaultCompressionLevelsDB,
    FileDB,
    SettingsDB,
)
from registry import compressor_registry
from services.job_process import JobCancelled, JobProcess, JobProcessError
from services import CompressionFailedError, run_compression_job


logger = logging.getLogger(__name__)


# How long the worker sleeps between polls when the queue is empty.
IDLE_POLL_SECONDS = 2.0
# How long the manager sleeps between checks when deciding whether to spawn
# more workers.
MANAGER_POLL_SECONDS = 0.5


def _is_worker_alive(worker_ref: dict) -> bool:
    return bool(worker_ref["thread"].is_alive())


def _request_worker_stop(worker_ref: dict) -> None:
    worker_ref["stop_event"].set()


def _process_compression_job(
    job: dict,
    *,
    file_db: FileDB,
    compression_db: CompressionDB,
    compression_relations_db: CompressionRelationsDB,
    settings_db: SettingsDB,
    default_compression_levels_db: DefaultCompressionLevelsDB,
    job_db: CompressionJobDB,
    shutdown: threading.Event | None = None,
) -> None:
    """Run a single claimed job and record its outcome.

    The job has already been transitioned to ``running`` by
    ``claim_next_queued_job``. All writes are scoped to this attempt.
    """
    job_id = job["id"]
    attempt_id = job["attempt_id"]
    user_id = job["user_id"]
    source_id = job["source_file_id"]

    source_metadata = file_db.get_file_metadata(source_id)
    if source_metadata is None or source_metadata.get("user_id") != user_id:
        # Source disappeared (deleted, expired by cleanup, or never existed
        # for this user) between submit and execution. Fail the job.
        job_db.mark_failed(job_id, "Source file no longer exists", attempt_id=attempt_id)
        return

    media_format = source_metadata["media_type"]
    compressor_type = compressor_registry.get_compressor_for_format(media_format)
    if compressor_type is None:
        job_db.mark_failed(
            job_id,
            f"No compressor found for {media_format}",
            attempt_id=attempt_id,
        )
        return

    try:
        compressed_metadata = run_compression_job(
            process=JobProcess(job_db, job_id, attempt_id, shutdown),
            source_metadata=source_metadata,
            compression_level=job.get("compression_level"),
            compressor_type=compressor_type,
            user_id=user_id,
            file_db=file_db,
            compression_db=compression_db,
            compression_relations_db=compression_relations_db,
            settings_db=settings_db,
            default_compression_levels_db=default_compression_levels_db,
        )
    except JobCancelled:
        logger.info("Job %s cancelled", job_id)
        return
    except (CompressionFailedError, JobProcessError) as exc:
        logger.warning("Job %s failed: %s", job_id, exc)
        job_db.mark_failed(job_id, str(exc), attempt_id=attempt_id)
        return
    except Exception as exc:  # noqa: BLE001 - defensive last-resort guard
        logger.exception("Unexpected error processing job %s", job_id)
        job_db.mark_failed(job_id, f"Internal error: {exc}", attempt_id=attempt_id)
        return

    job_db.mark_completed(job_id, output_file_id=compressed_metadata["id"], attempt_id=attempt_id)
    logger.info(
        "Job %s completed: %s compressed (output %s)",
        job_id, media_format, compressed_metadata["id"],
    )


def recover_compression_jobs() -> int:
    """Recover completed outputs and leave interrupted work for manual retry."""
    with (
        closing(CompressionJobDB()) as job_db,
        closing(CompressionDB()) as outputs,
        closing(CompressionRelationsDB()) as relations,
    ):
        job_db.recover_published_jobs(outputs, relations)
        affected = job_db.fail_running_jobs("Server restarted during processing. Retry the job to start again.")
    if affected:
        logger.warning("Marked %d interrupted compression job(s) failed on startup", affected)
    return affected


def compression_worker_task(
    stop_event: threading.Event | None = None,
    shutdown: threading.Event | None = None,
) -> None:
    """Main worker loop. Claims and processes jobs until ``stop_event`` is set.

    Each thread gets its own DB handles because ``sqlite3`` connections
    are not safe to share across threads. The worker keeps these handles
    for its lifetime.
    """
    with (
        closing(FileDB()) as file_db,
        closing(CompressionDB()) as compression_db,
        closing(CompressionRelationsDB()) as compression_relations_db,
        closing(SettingsDB()) as settings_db,
        closing(DefaultCompressionLevelsDB()) as default_compression_levels_db,
        closing(CompressionJobDB()) as job_db,
    ):
        logger.info("Compression queue worker started")
        while True:
            if (stop_event and stop_event.is_set()) or (shutdown and shutdown.is_set()):
                break

            try:
                job = job_db.claim_next_queued_job()
            except Exception:
                logger.exception("Failed to claim next job; backing off")
                job = None

            if job is None:
                # Sleep in small chunks so a stop_event is observed promptly.
                slept = 0.0
                while slept < IDLE_POLL_SECONDS:
                    if stop_event is not None and stop_event.is_set():
                        return
                    time.sleep(0.1)
                    slept += 0.1
                continue

            try:
                _process_compression_job(
                    job,
                    file_db=file_db,
                    compression_db=compression_db,
                    compression_relations_db=compression_relations_db,
                    settings_db=settings_db,
                    default_compression_levels_db=default_compression_levels_db,
                    job_db=job_db,
                    shutdown=shutdown,
                )
            except Exception:
                logger.exception("Worker loop caught unexpected error for job %s", job.get("id"))
                try:
                    job_db.mark_failed(job["id"], "Internal worker error", attempt_id=job["attempt_id"])
                except Exception:
                    logger.exception("Also failed to mark job %s as failed", job.get("id"))


def compression_worker_manager_task(
    stop_event: threading.Event | None = None,
    worker_concurrency: int | None = None,
) -> None:
    """Spawn compression workers lazily up to the configured concurrency.

    The manager itself is the only thread started eagerly at app boot. It
    watches for queued jobs and starts additional daemon workers only when the
    queue depth requires them.
    """
    settings = get_settings()
    max_workers = max(1, worker_concurrency or settings.compression_worker_concurrency)
    with closing(CompressionJobDB()) as job_db:
        _manage_workers(job_db, max_workers, stop_event)


def _manage_workers(job_db: CompressionJobDB, max_workers: int, stop_event: threading.Event | None) -> None:
    workers: list[dict] = []

    logger.info("Compression queue manager started (max workers=%d)", max_workers)
    while True:
        if stop_event is not None and stop_event.is_set():
            for worker in workers:
                _request_worker_stop(worker)
            for worker in workers:
                worker["thread"].join()
            return

        workers = [worker for worker in workers if _is_worker_alive(worker)]

        try:
            queued_jobs = job_db.count_jobs(status="queued")
        except Exception:
            logger.exception("Failed to inspect queue depth; backing off")
            queued_jobs = 0

        desired_workers = min(max_workers, queued_jobs)

        if len(workers) > desired_workers:
            excess_workers = len(workers) - desired_workers
            for worker in workers[-excess_workers:]:
                _request_worker_stop(worker)

        additional_workers = max(0, desired_workers - len(workers))
        for _ in range(additional_workers):
            worker_stop_event = threading.Event()
            worker = get_compression_worker_thread(stop_event=worker_stop_event, shutdown=stop_event)
            worker.start()
            workers.append({"thread": worker, "stop_event": worker_stop_event})

        slept = 0.0
        while slept < MANAGER_POLL_SECONDS:
            if stop_event is not None and stop_event.is_set():
                break
            time.sleep(0.1)
            slept += 0.1


def get_compression_worker_thread(
    stop_event: threading.Event | None = None,
    shutdown: threading.Event | None = None,
) -> threading.Thread:
    """Return a daemon thread targeting ``compression_worker_task``.

    The manager can retire an idle worker via stop_event. Only application
    shutdown should interrupt an active child process.
    """
    thread = threading.Thread(
        target=compression_worker_task,
        args=(stop_event, shutdown),
        name="compression-queue-worker",
        daemon=True,
    )
    return thread


def get_compression_worker_manager_thread(
    stop_event: threading.Event | None = None,
    worker_concurrency: int | None = None,
) -> threading.Thread:
    """Return a daemon thread targeting ``compression_worker_manager_task``."""
    thread = threading.Thread(
        target=compression_worker_manager_task,
        args=(stop_event, worker_concurrency),
        name="compression-queue-manager",
        daemon=True,
    )
    return thread
