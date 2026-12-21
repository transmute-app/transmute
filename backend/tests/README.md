# Tests

This package contains backend tests and test fixtures.

## Purpose

- Verify shared backend behavior, especially reusable helper logic and safety checks.
- Store fixture files used by backend tests.
- Keep test code separate from production modules while still following backend package boundaries.

## Contents

- `core/`: tests for shared helper and validation behavior.
- `fixtures/`: sample files used by media detection and related tests.
- `__init__.py`: package marker.

## Related Test Setup

- `backend/conftest.py` defines shared fixtures such as temporary directories and in-memory DB state.
- `backend/pytest.ini` sets `pythonpath = .` so backend modules can be imported directly during test runs.

## Extended conversion and compression tests

`make test-backend` skips the two suites that process real files from `assets/samples/`.
Run them locally with `make test-conversions` or `make test-compressions`.
The available cases depend on the tools installed when pytest collects the tests.
The Docker workflow sets `TRANSMUTE_REQUIRE_ALL_TOOLS=1` to fail collection
if any exported converter or compressor cannot register. Local runs leave
this unset so developers can work with a subset of the tools.
For a full run without loading your machine, use **Run workflow** on the
[extended tests page](https://github.com/transmute-app/transmute/actions/workflows/extended-tests.yml)
and select your branch.

The suites check registered inputs against the samples, reopen supported
outputs, and exercise extra presets on representative files. They also check
invalid inputs, compression effectiveness and lossless image and audio round
trips. Add a sample when registering a new input format.

The [extended workflow](../../.github/workflows/extended-tests.yml) uses the Docker
image's backend dependencies and runs both suites in parallel. Each shard
lists failures, skip reasons and its ten slowest tests in the run summary.
Open the job logs for full pytest output. Scheduled failures also open or
update a GitHub issue with links to the failed jobs and the same failure
details. Manual runs leave results in Actions.

The 14 conversion and two compression shards use the previous successful
run on the same branch. Each suite assigns the longest tests first to the
shard with the least estimated work. New cases use the suite mean. Without
matching history, pytest falls back to round-robin. Timing artifacts expire
after 21 days.

To reproduce a shard, use the same commit, dependencies and timing snapshot.
Find the previous run ID in **Load previous test durations** and run:

```bash
gh run download "$PREVIOUS_RUN_ID" -p 'extended-timings-*' -D history
jq -s 'add' history/*/timings.json > history.json
PYTEST_ADDOPTS="--shard 3 14 --shard-timings history.json" make test-conversions
```

Omit `--shard-timings history.json` for a round-robin run.

## How To Work In This Folder

- Group tests by the backend package they exercise.
- Prefer small focused tests with explicit fixture setup.
- Put reusable pytest fixtures in `backend/conftest.py` instead of duplicating setup in each test module.
- Add files to `fixtures/` only when the behavior depends on actual file contents or extensions.

## Practical Guidelines

- Match test names to the behavior under test, not to implementation details.
- When a helper accepts both raise and no-raise modes, test both paths.
- Use temporary directories or in-memory database state for side-effect-heavy tests.
- Keep fixture files minimal but realistic enough to exercise format detection and path validation.

## Typical Workflow

1. Add or update a test module under the package area being changed.
2. Reuse fixtures from `backend/conftest.py` where possible.
3. Add fixture files to `fixtures/` only if synthetic in-memory inputs are not enough.
4. Run the affected backend tests before merging changes.
