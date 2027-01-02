"""Produce the exhaustive, disjoint pytest lane plan used by CI.

Parallel lanes contain tests whose fixtures are process-local. Qt and mutation,
transaction, recovery, migration, and persistence-heavy tests remain serial.
Keeping the classifier in the repository makes CI's coverage claim auditable.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

# The line the shard plugin ends a run with when collected tests have no result (a pytest worker
# that ended is not replaced); scripts/run_test_matrix.py repeats it for the shard.
NOT_RUN_PREFIX = "Never ran: "

LANES = (
    "parallel-unit",
    "parallel-integration",
    "serial-stateful",
    "serial-qt",
)


@dataclass(frozen=True, slots=True)
class TestShard:
    name: str
    lane: str
    workers: int
    shard_index: int = 0
    shard_count: int = 1
    # The unit part whose file list a parallel-unit shard runs; empty means its own name.
    part: str = ""


# Each unit part gets its own file list *before* pytest starts. Index/count then split the
# collected cases of one list, balanced by the recorded times: the serial lanes, and since 0.9.2
# the automation part, whose two workers reached 3.4 of a Linux runner slot's 5 GiB in one
# process pair and took 64 of the local matrix's 82 minutes.
_COMMON_SHARDS = (
    TestShard("unit-rest", "parallel-unit", 3),
    TestShard("integration", "parallel-integration", 2),
    TestShard("stateful-1", "serial-stateful", 0, 0, 2),
    TestShard("stateful-2", "serial-stateful", 0, 1, 2),
)

QT_COUNTS = {"private": 5, "public": 11}


def _layout(layout: str) -> tuple[TestShard, ...]:
    qt = QT_COUNTS[layout]
    automation = 3 if layout == "public" else 2
    return (
        TestShard("unit", "parallel-unit", 2),
        *(
            TestShard(
                f"unit-automation-{i + 1}", "parallel-unit", 2, i, automation, "unit-automation"
            )
            for i in range(automation)
        ),
        *_COMMON_SHARDS,
        *(TestShard(f"qt-{i + 1}", "serial-qt", 0, i, qt) for i in range(qt)),
    )


# The local release matrix and both private runner modes use the same five Qt groups.
TEST_SHARDS = _layout("private")


def shards_for_layout(layout: str) -> tuple[TestShard, ...]:
    return TEST_SHARDS if layout == "private" else _layout(layout)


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


def unit_parts(paths: Sequence[str]) -> dict[str, list[str]]:
    """Preserve the unit lane's order, including new directories in the remainder."""
    parts: dict[str, list[str]] = {"unit": [], "unit-automation": [], "unit-rest": []}
    for path in paths:
        if path.startswith(("tests/unit/application/", "tests/unit/audio/", "examples/plugins/")):
            parts["unit"].append(path)
        elif path.startswith("tests/unit/automation/"):
            parts["unit-automation"].append(path)
        else:
            parts["unit-rest"].append(path)
    return parts


def file_list(shard: TestShard) -> str:
    """The file list a shard runs: its unit part, or its whole lane."""
    return (shard.part or shard.name) if shard.lane == "parallel-unit" else shard.lane


def files_by_shard(lanes: Mapping[str, list[str]], layout: str = "private") -> dict[str, list[str]]:
    """Bind each worker group to its argument file, checking the unit partition.

    Every file list is run by shards whose case indices are exactly 0 to count - 1, once each,
    so each collected case of each file runs in exactly one shard.
    """
    shards = shards_for_layout(layout)
    if {s.lane for s in shards} != set(LANES):
        raise SystemExit("Missing or unexpected CI lane")
    unit = lanes["parallel-unit"]
    parts = unit_parts(unit)
    names = [shard.name for shard in shards]
    units = {file_list(shard) for shard in shards if shard.lane == "parallel-unit"}
    if len(set(names)) != len(names) or units != set(parts):
        raise SystemExit(f"Invalid CI shard names: {names}, expected unit parts {list(parts)}")
    assigned = [path for name in parts for path in parts[name]]
    if not all(parts.values()) or len(assigned) != len(set(assigned)) or set(assigned) != set(unit):
        raise SystemExit("Invalid CI unit parts: empty, repeated or missing unit files")
    for name in dict.fromkeys(file_list(shard) for shard in shards):
        sharing = [shard for shard in shards if file_list(shard) == name]
        counts = {shard.shard_count for shard in sharing}
        indices = sorted(shard.shard_index for shard in sharing)
        if len(counts) != 1 or indices != list(range(sharing[0].shard_count)):
            raise SystemExit(
                f"Invalid CI case shards for {name}: indices {indices} of counts {sorted(counts)}"
            )
    return {
        shard.name: parts[file_list(shard)] if shard.lane == "parallel-unit" else lanes[shard.lane]
        for shard in shards
    }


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
    exhaustive, disjoint assignment without a coordinator. Balance timed Qt cases first,
    then spread untimed cases by file. Their cost is the measured mean because the many
    quick parameter checks make the median a poor estimate of a whole window's tests.
    Other lanes retain their median estimate and longest-first order.
    """

    if shard_count < 1:
        raise ValueError("shard_count must be positive")
    unique = tuple(dict.fromkeys(nodeids))
    known = [
        float(durations[nodeid])
        for nodeid in unique
        if nodeid in durations and float(durations[nodeid]) >= 0.0
    ]
    qt = all(nodeid.startswith("tests/ui/") for nodeid in unique)
    average = statistics.fmean if qt else statistics.median
    default_duration = average(known) if known else 1.0

    def estimate(nodeid: str) -> float:
        value = durations.get(nodeid, default_duration)
        return max(0.001, float(value))

    ordered = sorted(
        unique,
        key=lambda nodeid: (
            qt and nodeid not in durations,
            -estimate(nodeid),
            nodeid.partition("::")[0] if qt and nodeid not in durations else "",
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
    parser.add_argument("--layout", choices=QT_COUNTS, default="private")
    parser.add_argument("--list-shards", action="store_true")
    parser.add_argument(
        "--selection", action="store_true", help="print files and case split as JSON"
    )
    parser.add_argument("--lane", choices=LANES)
    parser.add_argument("--shard", action="append", help="one shard of the selected lane")
    parser.add_argument("--check-shards", nargs="+", help="verify the workflow evidence list")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--summary", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    result = plan(root)
    validate(result, root)
    shards = shards_for_layout(args.layout)
    files = files_by_shard(result, args.layout)
    if args.check_shards and Counter(args.check_shards) != Counter(files.keys()):
        parser.error(f"expected each shard exactly once: {', '.join(files)}")
    if args.selection and not args.shard:
        parser.error("a selection requires one shard")
    if args.shard:
        choices = {s.name: s for s in shards if s.lane == args.lane}
        if not args.lane or len(args.shard) != 1 or args.shard[0] not in choices:
            parser.error("select a lane and exactly one of its shards")
        if args.selection:
            part = choices[args.shard[0]]
            print(
                json.dumps(
                    {
                        "files": files[part.name],
                        "shard_index": part.shard_index,
                        "shard_count": part.shard_count,
                        "workers": part.workers,
                    }
                )
            )
            return 0
    elif args.lane == "parallel-unit":
        parser.error("parallel-unit requires --shard")
    if args.list_shards:
        print("\n".join(files))
        return 0
    if args.summary:
        for lane, paths in result.items():
            print(f"{lane}: {len(paths)} files")
        for shard in shards:
            if shard.lane == "parallel-unit":
                cases = (
                    f", cases {shard.shard_index + 1} of {shard.shard_count}"
                    if shard.shard_count > 1
                    else ""
                )
                print(f"  {shard.name}: {len(files[shard.name])} files{cases}")
    if args.lane:
        print("\n".join(files[args.shard[0]] if args.shard else result[args.lane]))
    if not (args.check or args.check_shards or args.summary or args.lane):
        parser.error("one of --check, --check-shards, --summary, or --lane is required")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
