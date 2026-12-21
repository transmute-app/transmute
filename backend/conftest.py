import pytest
from pathlib import Path
from db import FileDB


def pytest_addoption(parser):
    parser.addoption(
        "--shard", nargs=2, type=int, metavar=("INDEX", "TOTAL"),
        help="Run one of TOTAL test shards (INDEX starts at 1)",
    )
    parser.addoption(
        "--shard-timings", type=Path,
        help="JSON mapping pytest case names to seconds, shared by all shards",
    )


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    shard = config.getoption("--shard")
    if shard is None:
        return

    index, total = shard
    if not 1 <= index <= total:
        raise pytest.UsageError("--shard requires 1 <= INDEX <= TOTAL")

    from tests.sharding import shard_assignments

    assignments = shard_assignments([item.name for item in items], total, config.getoption("--shard-timings"))
    selected, deselected = [], []
    for item, assigned in zip(items, assignments, strict=True):
        (selected if assigned == index else deselected).append(item)
    items[:] = selected
    config.hook.pytest_deselected(items=deselected)


@pytest.fixture
def safe_path_test_settings(tmp_path, monkeypatch):
    class SafePathTestSettings:
        db_path: Path = ":memory:"
        upload_dir: Path = tmp_path / "uploads"
        tmp_dir: Path = tmp_path / "tmp"
        output_dir: Path = tmp_path / "outputs"

    settings = SafePathTestSettings()

    settings.upload_dir.mkdir()
    settings.tmp_dir.mkdir()
    settings.output_dir.mkdir()

    monkeypatch.setattr('core.helper_functions.get_settings', lambda: settings)

    return settings

@pytest.fixture
def tmp_db(safe_path_test_settings, monkeypatch):
    monkeypatch.setattr('core.helper_functions.get_settings', lambda: safe_path_test_settings)
    monkeypatch.setattr(FileDB, 'DB_PATH', ':memory:')
    db = FileDB()
    yield db
    db.close()
