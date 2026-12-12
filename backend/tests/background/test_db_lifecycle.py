"""Background threads must release SQLite handles without waiting for GC."""
import sqlite3
import threading
from unittest.mock import Mock

import pytest

from background import cleanup, compression_queue, conversion_queue


@pytest.fixture
def connections(monkeypatch, tmp_path):
    # Retain the connections so garbage collection cannot hide a missing close.
    opened = []
    connect = sqlite3.connect

    def track(database, *args, **kwargs):
        conn = connect(tmp_path / "jobs.db", *args, **kwargs)
        opened.append(conn)
        return conn

    monkeypatch.setattr(sqlite3, "connect", track)
    yield opened
    for conn in opened:
        conn.close()


def assert_closed(connections):
    assert connections
    for conn in connections:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            conn.execute("SELECT 1")


@pytest.mark.parametrize("task", [
    conversion_queue.conversion_worker_task,
    compression_queue.compression_worker_task,
    conversion_queue.conversion_worker_manager_task,
    compression_queue.compression_worker_manager_task,
])
def test_queue_shutdown_closes_connections(task, connections):
    stop = threading.Event()
    stop.set()
    task(stop_event=stop)
    assert_closed(connections)


@pytest.mark.parametrize("queue,worker", [
    (conversion_queue, conversion_queue.conversion_worker_task),
    (compression_queue, compression_queue.compression_worker_task),
])
def test_worker_setup_error_closes_previous_handles(queue, worker, connections, monkeypatch):
    monkeypatch.setattr(queue, "SettingsDB", Mock(side_effect=RuntimeError("setup failed")))
    stop = threading.Event()
    stop.set()
    with pytest.raises(RuntimeError, match="setup failed"):
        worker(stop_event=stop)
    assert_closed(connections)


@pytest.mark.parametrize("recover", [
    conversion_queue.recover_running_jobs,
    compression_queue.recover_compression_jobs,
])
def test_recovery_closes_connections(recover, connections):
    recover()
    assert_closed(connections)


def test_cleanup_closes_connections_before_sleep(connections, monkeypatch):
    monkeypatch.setattr(cleanup, "chunk_cleanup_logic", Mock())
    shutdown = Mock(spec=threading.Event)
    shutdown.is_set.return_value = False

    def stop_after_one_pass(timeout):
        assert_closed(connections)
        return True

    shutdown.wait.side_effect = stop_after_one_pass
    cleanup.file_cleanup_task(shutdown)
    shutdown.wait.assert_called_once()
