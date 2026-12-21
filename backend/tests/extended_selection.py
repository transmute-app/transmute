"""Plan PR shards from the cases pytest collected in the backend image."""

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGES = {"converters": "conversions", "compressors": "compressions"}


def relevant(filename: str) -> bool:
    """Filter the merge diff before paying for the Docker image."""
    if filename.startswith("assets/samples/"):
        return True
    if filename.startswith("backend/tests/flows/"):
        # The API workflow runs these against its own disposable app.
        return False
    if filename.startswith(("backend/", "docker/")):
        if filename.endswith(".md"):
            return False
        # Ordinary unit tests run separately, often alongside a converter edit.
        path = Path(filename)
        if filename.startswith("backend/tests/") and path.name.startswith("test_"):
            return path.name in {"test_all_conversions.py", "test_all_compressions.py"}
        return True
    return filename.startswith(".github/actions/extended-tests/") or filename in {
        "requirements.txt", ".dockerignore", ".github/workflows/extended-tests.yml",
        ".github/scripts/extended_test_summary.py",
    }


def dependencies(path: Path) -> set[str]:
    """Find local imports, including lazy imports and subprocess workers."""
    package = path.parent.name
    imports = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level == 1:
                module = f"{package}.{module}" if module else package
            if module in PACKAGES:
                imports.update(f"{module}.{alias.name}" for alias in node.names)
            else:
                imports.add(module)
        elif isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.endswith(".py"):
            imports.add(f"{package}.{Path(node.value).stem}")
    return imports


def targets(paths: list[str], implementations: dict[str, str]):
    """Return full suites, affected class names and changed sample names."""
    full, changed, samples = set(), set(), set()
    for filename in paths:
        path = Path(filename)
        if path.parent == Path("assets/samples") and (ROOT / path).is_file():
            samples.add(path.name)
        elif path.parent in (Path("backend/converters"), Path("backend/compressors")):
            package = path.parent.name
            if path.name in {"__init__.py", "converter_interface.py", "compressor_interface.py"}:
                full.add(PACKAGES[package])
            elif path.suffix == ".py" and (ROOT / path).is_file():
                changed.add(f"{package}.{path.stem}")
            else:
                full.add(PACKAGES[package])
        else:
            # Includes shared code, build inputs and deleted samples.
            full.update(PACKAGES.values())

    affected = set()
    if changed:
        graph = {
            f"{package}.{file.stem}": dependencies(file)
            for package in PACKAGES
            for file in (ROOT / "backend" / package).glob("*.py")
            if file.name != "__init__.py"
        }
        for source in changed:
            modules = {source}
            while consumers := {key for key, deps in graph.items() if deps & modules} - modules:
                modules.update(consumers)
            classes = {name for name, module in implementations.items() if module in modules}
            if not classes:
                # A helper with no identifiable consumers may be loaded dynamically.
                full.add(PACKAGES[source.split(".")[0]])
            affected.update(classes)

    return full, affected, samples


def select_cases(cases, full, affected, samples):
    """Select the union of routes and fixtures plus the suite-wide checks."""
    selected = {}
    covered_classes, covered_samples = set(), set()
    for suite, entries in cases.items():
        matches = []
        checks = []
        for name, implementation, sample in entries:
            if sample is None:
                checks.append(name)
            elif suite in full or implementation in affected or sample in samples:
                matches.append(name)
                covered_classes.add(implementation)
                covered_samples.add(sample)
        if matches or suite in full:
            selected[suite] = matches + checks

    missing = (affected - covered_classes) | (samples - covered_samples)
    if missing:
        raise ValueError(f"No extended cases for: {', '.join(sorted(missing))}")
    return selected


def write_plan(items, changes: Path, timings: Path | None):
    from registry import compressor_registry, registry
    from tests.sharding import plan_shards

    paths = changes.read_bytes().decode().rstrip("\0").split("\0")
    implementations = {
        name: cls.__module__
        for group in (registry.converters, compressor_registry.compressors)
        for name, cls in group.items()
    }
    full, affected, samples = targets(paths, implementations)
    cases = {suite: [] for suite in PACKAGES.values()}
    for item in items:
        suite = PACKAGES[item.path.parent.name]
        params = item.callspec.params if hasattr(item, "callspec") else {}
        cases[suite].append((item.name, params.get("implementation"), params.get("sample_name")))

    selected = select_cases(cases, full, affected, samples)
    plans = {}
    for suite, names in selected.items():
        limit = 14 if suite == "conversions" else 2
        plans[suite] = plan_shards(names, limit, timings)
    if not plans:
        raise ValueError("No extended tests matched the requested changes")
    (changes.parent / "plan.json").write_text(json.dumps(plans), encoding="utf-8")


if __name__ == "__main__":
    # Preserve git's NUL separators so filenames never become shell syntax.
    for raw in sys.stdin.buffer.read().split(b"\0"):
        if raw and relevant(raw.decode(errors="surrogateescape")):
            sys.stdout.buffer.write(raw + b"\0")
