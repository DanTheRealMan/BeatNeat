"""Produce the exhaustive, disjoint pytest lane plan used by CI.

Parallel lanes contain tests whose fixtures are process-local. Qt and mutation,
transaction, recovery, migration, and persistence-heavy tests remain serial.
Keeping the classifier in the repository makes CI's coverage claim auditable.
"""

from __future__ import annotations

import argparse
import hashlib
import statistics
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path

LANES = (
    "parallel-unit",
    "parallel-integration",
    "serial-stateful",
    "serial-qt",
)

STATEFUL_MARKERS = (
    "artwork_mutation",
    "artwork_projection",
    "artwork_recovery",
    "artwork_schema",
    "artwork_transaction",
    "backup_retention",
    "bulk_file_transaction",
    "bulk_metadata_mutation",
    "database",
    "duplicate_recovery",
    "duplicate_recycle",
    "file_projection",
    "file_transaction",
    "filename_rename",
    # 0.8.36 (part IN): the guided installer end to end (several uv syncs and servers).
    "installer_end_to_end",
    "migration",
    "mutation_journal",
    "mutation_plan",
    "metadata_mutation",
    "metadata_state_backfill",
    "pipeline_persistence",
    "recovery_",
    "release_artifact",
    "release_evidence",
    "review_decision_history",
    "settings_persistence",
    "uat_seed",
    "ui_state_persistence",
)


def discover(root: Path) -> list[Path]:
    # 0.8.62 (plugins that propose): the example plugins' own tests (examples/plugins/*/tests)
    # run in the unit lane too.
    found = [path for path in (root / "tests").rglob("test_*.py") if path.is_file()]
    found += [
        path for path in (root / "examples" / "plugins").glob("*/tests/test_*.py") if path.is_file()
    ]
    return sorted(found)


def lane_for(path: Path, root: Path) -> str:
    relative = path.relative_to(root).as_posix()
    name = path.stem.lower()
    if relative.startswith("tests/ui/"):
        return "serial-qt"
    if relative.startswith("tests/performance/") or any(
        marker in name for marker in STATEFUL_MARKERS
    ):
        return "serial-stateful"
    if relative.startswith("tests/integration/"):
        return "parallel-integration"
    return "parallel-unit"


def plan(root: Path) -> dict[str, list[str]]:
    result = {lane: [] for lane in LANES}
    for path in discover(root):
        result[lane_for(path, root)].append(path.relative_to(root).as_posix())
    return result


def shard_for(nodeid: str, shard_count: int) -> int:
    """Assign a collected test case to a stable, process-isolated CI shard."""
    if shard_count < 1:
        raise ValueError("shard_count must be positive")
    digest = hashlib.sha256(nodeid.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], byteorder="big") % shard_count


def timing_balanced_shards(
    nodeids: Sequence[str],
    shard_count: int,
    durations: Mapping[str, float],
) -> dict[str, int]:
    """Assign cases with longest-processing-time balancing and stable tie breaks.

    Every pytest process collects the same lane before deselection, so this produces an
    exhaustive, disjoint assignment without a coordinator. Unknown cases receive the median
    retained duration, preventing new tests from clustering on one shard.
    """

    if shard_count < 1:
        raise ValueError("shard_count must be positive")
    unique = tuple(dict.fromkeys(nodeids))
    known = [
        float(durations[nodeid])
        for nodeid in unique
        if nodeid in durations and float(durations[nodeid]) >= 0.0
    ]
    default_duration = statistics.median(known) if known else 1.0

    def estimate(nodeid: str) -> float:
        value = durations.get(nodeid, default_duration)
        return max(0.001, float(value))

    ordered = sorted(
        unique,
        key=lambda nodeid: (
            -estimate(nodeid),
            hashlib.sha256(nodeid.encode("utf-8")).hexdigest(),
            nodeid,
        ),
    )
    loads = [0.0] * shard_count
    counts = [0] * shard_count
    assignment: dict[str, int] = {}
    for nodeid in ordered:
        target = min(range(shard_count), key=lambda index: (loads[index], counts[index], index))
        assignment[nodeid] = target
        loads[target] += estimate(nodeid)
        counts[target] += 1
    return assignment


def validate(result: dict[str, list[str]], root: Path) -> None:
    discovered = {path.relative_to(root).as_posix() for path in discover(root)}
    assigned = [path for paths in result.values() for path in paths]
    duplicates = sorted(path for path, count in Counter(assigned).items() if count != 1)
    missing = sorted(discovered - set(assigned))
    unexpected = sorted(set(assigned) - discovered)
    empty = [lane for lane, paths in result.items() if not paths]
    if duplicates or missing or unexpected or empty:
        raise SystemExit(
            "Invalid CI test plan: "
            f"duplicates={duplicates}, missing={missing}, unexpected={unexpected}, empty={empty}"
        )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--lane", choices=LANES)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--summary", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    result = plan(root)
    validate(result, root)
    if args.summary:
        for lane, paths in result.items():
            print(f"{lane}: {len(paths)} files")
    if args.lane:
        print("\n".join(result[args.lane]))
    if not (args.check or args.summary or args.lane):
        parser.error("one of --check, --summary, or --lane is required")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
