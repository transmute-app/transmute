import json
from pathlib import Path

import pytest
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
    parser.addoption("--extended-changes", type=Path, help="Plan extended shards from NUL-separated changed paths")
    parser.addoption("--shard-plan", type=Path, help="Run a precomputed mapping of test names to shard numbers")


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    changes = config.getoption("--extended-changes")
    if changes is not None:
        from tests.extended_selection import write_plan

        if not config.option.collectonly:
            raise pytest.UsageError("--extended-changes requires --collect-only")
        try:
            write_plan(items, changes, config.getoption("--shard-timings"))
        except ValueError as error:
            raise pytest.UsageError(str(error)) from error
        return

    shard = config.getoption("--shard")
    if shard is None:
        return

    index, total = shard
    if not 1 <= index <= total:
        raise pytest.UsageError("--shard requires 1 <= INDEX <= TOTAL")

    from tests.sharding import shard_assignments

    names = [item.name for item in items]
    plan = config.getoption("--shard-plan")
    if plan is not None:
        mapping = json.loads(plan.read_text(encoding="utf-8"))
        if mapping.keys() - set(names) or set(mapping.values()) != set(range(1, total + 1)):
            raise pytest.UsageError("Extended shard plan does not match collected tests or shard count")
        assignments = [mapping.get(name) for name in names]
    else:
        assignments = shard_assignments(names, total, config.getoption("--shard-timings"))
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
