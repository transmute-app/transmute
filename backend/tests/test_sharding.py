import json

from tests.sharding import shard_assignments


def test_balance_slow_tests_and_assign_each_case_once(tmp_path):
    timings = tmp_path / "timings.json"
    timings.write_text(json.dumps({"a": 10, "b": 1, "c": 9, "d": 2, "removed": 300}))
    names = list("abcd")
    # Round-robin would put both slow cases on shard 1 (19s vs 3s).
    assert shard_assignments(names, 2, timings) == [1, 1, 2, 2]
    # A new case gets the mean of current tests and ties use collection order.
    assert shard_assignments(names + ["new"], 2, timings) == [1, 1, 2, 1, 2]


def test_round_robin_without_usable_history(tmp_path, capsys):
    names = list("abcde")
    path = tmp_path / "missing.json"
    assert shard_assignments(names, 3, None) == [1, 2, 3, 1, 2]
    assert not capsys.readouterr().out
    assert shard_assignments(names, 3, path) == [1, 2, 3, 1, 2]
    assert f"Cannot load shard timings from {path}" in capsys.readouterr().out
    for data in ("{", "[]", '{"old":3}', '{"a":-1,"b":null,"c":"slow"}'):
        path.write_text(data)
        assert shard_assignments(names, 3, path) == [1, 2, 3, 1, 2]
    assert "Using round-robin" in capsys.readouterr().out
