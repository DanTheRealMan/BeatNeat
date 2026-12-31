"""Read, merge, and retain pytest JUnit durations for balanced future CI shards."""

from __future__ import annotations

import argparse
import json
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1


def load_durations(path: Path) -> dict[str, float]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("unsupported timing baseline schema")
    raw = payload.get("tests")
    if not isinstance(raw, dict):
        raise ValueError("timing baseline omitted the tests mapping")
    durations: dict[str, float] = {}
    for nodeid, value in raw.items():
        if (
            not isinstance(nodeid, str)
            or isinstance(value, bool)
            or not isinstance(value, (int, float))
        ):
            raise TypeError("timing entries must map test node IDs to seconds")
        seconds = float(value)
        if seconds < 0.0 or seconds > 3_600.0:
            raise ValueError("timing entries must be between zero and 3,600 seconds")
        durations[nodeid] = seconds
    return durations


def junit_durations(paths: Iterable[Path], root: Path) -> dict[str, float]:
    durations: dict[str, float] = {}
    for path in paths:
        document = ET.parse(path)
        for case in document.iter("testcase"):
            classname = case.get("classname", "").strip()
            name = case.get("name", "").strip()
            if not classname or not name:
                continue
            nodeid = junit_nodeid(classname, name, root)
            seconds = float(case.get("time", "0") or 0.0)
            durations[nodeid] = max(durations.get(nodeid, 0.0), seconds)
    return durations


def merge_durations(
    previous: dict[str, float], current: dict[str, float], *, current_weight: float = 0.35
) -> dict[str, float]:
    if not 0.0 < current_weight <= 1.0:
        raise ValueError("current timing weight must be greater than zero and at most one")
    merged = dict(previous)
    for nodeid, seconds in current.items():
        old = previous.get(nodeid)
        merged[nodeid] = (
            seconds if old is None else old * (1.0 - current_weight) + seconds * current_weight
        )
    return {nodeid: round(value, 6) for nodeid, value in sorted(merged.items())}


def write_baseline(
    path: Path,
    durations: dict[str, float],
    *,
    source: str,
) -> None:
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(UTC).isoformat(),
        "source": source,
        "tests": {nodeid: round(seconds, 6) for nodeid, seconds in sorted(durations.items())},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def junit_nodeid(classname: str, name: str, root: Path) -> str:
    """Reconstruct the original pytest ID from a JUnit case."""
    parts = classname.split(".")
    module_length = len(parts)
    while module_length:
        candidate = root.joinpath(*parts[:module_length]).with_suffix(".py")
        if candidate.is_file():
            relative = candidate.relative_to(root).as_posix()
            classes = parts[module_length:]
            return "::".join((relative, *classes, name))
        module_length -= 1
    raise ValueError(f"JUnit classname does not resolve to a repository test: {classname}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("junit", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--source", default="local JUnit evidence")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    previous = load_durations(args.previous) if args.previous and args.previous.exists() else {}
    current = junit_durations(args.junit, root)
    write_baseline(args.output, merge_durations(previous, current), source=args.source)
    print(f"wrote {len(current):,} current test timings to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
