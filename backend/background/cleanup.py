import logging
import calendar
import threading
import time
import shutil
import os

from contextlib import closing
from pathlib import Path
from db import (
    FileDB, ConversionDB, ConversionRelationsDB, SettingsDB, DefaultFormatsDB, UserDB, ApiKeyDB,
    ConversionJobDB, CompressionDB, CompressionRelationsDB, CompressionJobDB,
)
# Conversion and compression jobs share the same status vocabulary.
from db.conversion_job_db import TERMINAL_STATUSES
from core import delete_file_and_metadata, get_settings


logger = logging.getLogger(__name__)

def file_cleanup_logic(
    file_db: FileDB,
    conversion_relations_db: ConversionRelationsDB = None,
    compression_relations_db: CompressionRelationsDB = None,
) -> None:
    """Delete files that have exceeded the configured cleanup TTL.

    Reads cleanup settings from the first admin user's configuration.
    Files are cleaned up regardless of user ownership as this is a
    system maintenance task.
    """
    now = time.time()
    with closing(SettingsDB()) as settings_db:
        admin_settings = settings_db.get_admin_cleanup_settings()
    cleanup_enabled = admin_settings["cleanup_enabled"]
    ttl_minutes = admin_settings["cleanup_ttl_minutes"]

    if not cleanup_enabled:
        return

    all_files = file_db.list_files()

    for file in all_files:
        created_at_timestamp = file.get('created_at')  # Example: 2026-02-28 19:25:43
        if created_at_timestamp:
            created_at = calendar.timegm(time.strptime(created_at_timestamp, "%Y-%m-%d %H:%M:%S"))
            if now - created_at > ttl_minutes * 60:  # If the file was created more than the TTL seconds ago
                delete_file_and_metadata(file['id'], file_db)
                if conversion_relations_db:
                    # Additional cleanup logic for conversion relations
                    conversion_relations_db.delete_relation_by_converted(file['id'])
                if compression_relations_db:
                    compression_relations_db.delete_relation_by_compressed(file['id'])


def job_cleanup_logic(job_db) -> None:
    """Delete finished jobs that have exceeded the configured cleanup TTL.

    Job rows outlive the files they produce. A failed or cancelled job never
    writes an output file, so ``file_cleanup_logic`` has nothing to delete for
    it and its row would stay on the Jobs page forever; a completed job's row
    is left orphaned once its converted file expires. Queued and running jobs
    are owned by the worker and are never touched here.

    Args:
        job_db: A ``ConversionJobDB`` or ``CompressionJobDB`` instance.
    """
    now = time.time()
    with closing(SettingsDB()) as settings_db:
        admin_settings = settings_db.get_admin_cleanup_settings()
    cleanup_enabled = admin_settings["cleanup_enabled"]
    ttl_minutes = admin_settings["cleanup_ttl_minutes"]

    if not cleanup_enabled:
        return

    for job in job_db.list_jobs():
        if job.get("status") not in TERMINAL_STATUSES:
            continue
        # Age the job from when it finished, not when it was created, so a job
        # that waited in the queue still gets the full TTL to be read. Rows
        # written before completed_at existed fall back to created_at.
        finished_timestamp = job.get("completed_at") or job.get("created_at")
        if finished_timestamp:
            finished_at = calendar.timegm(time.strptime(finished_timestamp, "%Y-%m-%d %H:%M:%S"))
            if now - finished_at > ttl_minutes * 60:
                job_db.delete_job(job["id"])


def guest_cleanup_logic() -> None:
    """Delete expired guest users and all their associated data."""
    with closing(UserDB()) as user_db:
        expired_guests = user_db.list_expired_guests()
        if not expired_guests:
            return

        with (
            closing(FileDB()) as file_db,
            closing(ConversionDB()) as conversion_db,
            closing(ConversionRelationsDB()) as conversion_relations_db,
            closing(CompressionDB()) as compression_db,
            closing(CompressionRelationsDB()) as compression_relations_db,
            closing(SettingsDB()) as settings_db,
            closing(DefaultFormatsDB()) as default_formats_db,
            closing(ApiKeyDB()) as api_key_db,
        ):
            for guest in expired_guests:
                guest_uuid = guest["uuid"]
                api_key_db.delete_all_keys_for_user(guest_uuid)
                for f in file_db.list_files(user_id=guest_uuid):
                    delete_file_and_metadata(f["id"], file_db, raise_if_not_found=False)
                for c in conversion_db.list_files(user_id=guest_uuid):
                    delete_file_and_metadata(c["id"], conversion_db, raise_if_not_found=False)
                    conversion_relations_db.delete_relation_by_converted(c["id"])
                for c in compression_db.list_files(user_id=guest_uuid):
                    delete_file_and_metadata(c["id"], compression_db, raise_if_not_found=False)
                    compression_relations_db.delete_relation_by_compressed(c["id"])
                settings_db.delete_settings(guest_uuid)
                default_formats_db.delete_all(guest_uuid)
                user_db.delete_user(guest_uuid)
                logger.info("Deleted expired guest user %s", guest_uuid)


def chunk_cleanup_logic() -> None:
    """Remove stale incomplete chunked upload sessions older than 24 hours."""
    settings = get_settings()
    chunks_dir = settings.chunks_dir
    if not chunks_dir or not chunks_dir.is_dir():
        return

    cutoff = time.time() - 86400
    for entry in chunks_dir.iterdir():
        if not entry.is_dir():
            continue
        try:
            if entry.stat().st_mtime < cutoff:
                shutil.rmtree(entry, ignore_errors=True)
                logger.info("Removed stale chunked upload session %s", entry.name)
        except OSError:
            logger.exception("Failed to clean up chunk session %s", entry.name)


def file_cleanup_task(stop_event: threading.Event | None = None) -> None:
    """Clean expired files, jobs and sessions once a minute until shutdown."""
    stop_event = stop_event or threading.Event()
    while not stop_event.is_set():
        try:
            with closing(FileDB()) as files:
                file_cleanup_logic(files)
            with closing(ConversionDB()) as outputs, closing(ConversionRelationsDB()) as relations:
                file_cleanup_logic(outputs, relations)
            with closing(CompressionDB()) as outputs, closing(CompressionRelationsDB()) as relations:
                file_cleanup_logic(outputs, compression_relations_db=relations)
            with closing(ConversionJobDB()) as jobs:
                job_cleanup_logic(jobs)
            with closing(CompressionJobDB()) as jobs:
                job_cleanup_logic(jobs)
            guest_cleanup_logic()
            chunk_cleanup_logic()
        except Exception:
            logger.exception("Cleanup error")
        if stop_event.wait(60):
            return


def get_upload_cleanup_thread(stop_event: threading.Event | None = None) -> threading.Thread:
    """Create and return a daemon thread that runs the file cleanup task.

    The returned thread is configured as a daemon so it will not prevent the
    main process from exiting. The caller is responsible for starting the
    thread.

    Returns:
        A daemon Thread targeting file_cleanup_task, ready to be started.
    """
    return threading.Thread(target=file_cleanup_task, args=(stop_event,), daemon=True)
