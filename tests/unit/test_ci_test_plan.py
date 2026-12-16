from __future__ import annotations

from pathlib import Path

from scripts.ci_test_plan import (
    LANES,
    discover,
    lane_for,
    plan,
    shard_for,
    timing_balanced_shards,
    validate,
)


def test_ci_test_plan_is_exhaustive_disjoint_and_nonempty() -> None:
    root = Path(__file__).resolve().parents[2]
    result = plan(root)

    validate(result, root)

    discovered = {path.relative_to(root).as_posix() for path in discover(root)}
    assigned = [path for lane in LANES for path in result[lane]]
    assert set(assigned) == discovered
    assert len(assigned) == len(discovered)


def test_ci_test_plan_keeps_unsafe_families_serial() -> None:
    root = Path(__file__).resolve().parents[2]

    assert lane_for(root / "tests/ui/test_main_window.py", root) == "serial-qt"
    assert (
        lane_for(root / "tests/integration/test_file_transaction_recovery.py", root)
        == "serial-stateful"
    )
    assert (
        lane_for(root / "tests/unit/application/test_metadata_mutation.py", root)
        == "serial-stateful"
    )
    assert (
        lane_for(root / "tests/integration/test_identification_service.py", root)
        == "parallel-integration"
    )


def test_case_shards_are_stable_disjoint_and_exhaustive() -> None:
    nodeids = [f"tests/ui/test_main_window.py::test_case_{index}" for index in range(200)]

    partitions = [
        {nodeid for nodeid in nodeids if shard_for(nodeid, 3) == shard_index}
        for shard_index in range(3)
    ]

    assert set().union(*partitions) == set(nodeids)
    assert sum(len(partition) for partition in partitions) == len(nodeids)
    assert max(map(len, partitions)) - min(map(len, partitions)) < 30


def test_timing_balanced_shards_are_stable_disjoint_and_reduce_predicted_tail() -> None:
    nodeids = [f"tests/ui/test_main_window.py::test_case_{index}" for index in range(12)]
    durations = {nodeid: 1.0 for nodeid in nodeids}
    durations[nodeids[0]] = 40.0
    durations[nodeids[1]] = 30.0
    durations[nodeids[2]] = 20.0

    first = timing_balanced_shards(nodeids, 3, durations)
    second = timing_balanced_shards(list(reversed(nodeids)), 3, durations)

    assert first == second
    assert set(first) == set(nodeids)
    loads = [
        sum(durations[nodeid] for nodeid, shard in first.items() if shard == index)
        for index in range(3)
    ]
    hash_loads = [
        sum(durations[nodeid] for nodeid in nodeids if shard_for(nodeid, 3) == index)
        for index in range(3)
    ]
    assert max(loads) < max(hash_loads)
    assert set(first.values()) == {0, 1, 2}
