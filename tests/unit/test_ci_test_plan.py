from __future__ import annotations

import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest
from scripts import ci_test_plan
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


def test_unit_parts_partition_only_the_parallel_files_before_collection() -> None:
    root = Path(__file__).resolve().parents[2]
    lanes = plan(root)
    files = ci_test_plan.files_by_shard(lanes)
    unit = lanes["parallel-unit"]
    assert files["unit"] == [
        path
        for path in unit
        if path.startswith(("tests/unit/application/", "tests/unit/audio/", "examples/plugins/"))
    ]
    automation = [p for p in unit if p.startswith("tests/unit/automation/")]
    # 0.9.2: both automation shards collect the whole automation list; index/count split its cases.
    assert files["unit-automation-1"] == files["unit-automation-2"] == automation
    assert any(p.startswith("examples/plugins/") for p in files["unit"])
    assert any(p.startswith("tests/unit/audio/test_v0862_matroska") for p in files["unit"])
    assert "tests/test_bootstrap.py" in files["unit-rest"]
    assert Counter(files["unit"] + automation + files["unit-rest"]) == Counter(unit)
    for shard in ci_test_plan.TEST_SHARDS:
        assert files[shard.name]
        if shard.lane != "parallel-unit":
            assert files[shard.name] == lanes[shard.lane]


@pytest.mark.parametrize(("layout", "automation", "qt"), [("private", 2, 5), ("public", 3, 11)])
def test_every_file_list_is_split_into_all_of_its_case_shards_once(
    layout: str, automation: int, qt: int
) -> None:
    """Each list (a unit part, or a whole serial lane) runs in shards 0 .. count - 1, once each,
    so every collected case runs in exactly one shard."""
    by_list: dict[str, list[ci_test_plan.TestShard]] = {}
    for shard in ci_test_plan.shards_for_layout(layout):
        by_list.setdefault(ci_test_plan.file_list(shard), []).append(shard)
    assert {name: len(shards) for name, shards in by_list.items()} == {
        "unit": 1,
        "unit-automation": automation,
        "unit-rest": 1,
        "parallel-integration": 1,
        "serial-stateful": 2,
        "serial-qt": qt,
    }
    for shards in by_list.values():
        assert {shard.shard_count for shard in shards} == {len(shards)}
        assert sorted(shard.shard_index for shard in shards) == list(range(len(shards)))


def test_new_unit_directories_fall_into_the_remainder_in_lane_order() -> None:
    files = ["tests/unit/audio/test_a.py", "tests/unit/automation/test_b.py"]
    rest = ["tests/unit/automation_extra/test_c.py", "tests/unit/new/test_d.py"]
    assert ci_test_plan.unit_parts(files + rest)["unit-rest"] == rest


@pytest.mark.parametrize(
    "fault",
    ["missing", "duplicate", "unknown", "empty", "case gap", "case twice", "counts differ"],
)
def test_invalid_unit_plan_cannot_supply_a_pytest_file_list(
    fault: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    lanes = plan(Path(__file__).resolve().parents[2])
    shards = list(ci_test_plan.TEST_SHARDS)
    first = next(s for s in shards if s.name == "unit")
    second = next(s for s in shards if s.name == "unit-automation-2")
    if fault == "missing":
        shards.remove(first)
    elif fault == "duplicate":
        shards.append(first)
    elif fault == "unknown":
        shards.append(ci_test_plan.TestShard("unexpected", first.lane, 1))
    elif fault == "case gap":  # cases 1 of 2 run twice, cases 2 of 2 never
        shards[shards.index(second)] = replace(second, shard_index=0)
    elif fault == "case twice":
        shards.append(replace(second, name="unit-automation-3"))
    elif fault == "counts differ":
        shards[shards.index(second)] = replace(second, shard_count=3)
    else:
        lanes["parallel-unit"] = ["tests/unit/audio/test_a.py"]
    monkeypatch.setattr(ci_test_plan, "TEST_SHARDS", tuple(shards))
    with pytest.raises(SystemExit, match="Invalid CI"):
        ci_test_plan.files_by_shard(lanes)


@pytest.mark.parametrize(
    "args",
    [
        ["--lane", "parallel-unit"],
        ["--lane", "parallel-unit", "--shard", "unknown"],
        ["--lane", "parallel-unit", "--shard", "unit", "--shard", "unit"],
        ["--lane", "parallel-unit", "--shard", "integration"],
        ["--lane", "serial-qt", "--shard", "unit"],
        ["--shard", "unit"],
    ],
)
def test_incomplete_or_mismatched_selection_prints_no_paths(
    args: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["ci_test_plan.py", *args])
    with pytest.raises(SystemExit) as error:
        ci_test_plan.main()
    assert error.value.code == 2
    assert not capsys.readouterr().out


def test_ci_selector_returns_the_same_files_as_the_local_runner(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = Path(__file__).resolve().parents[2]
    files = ci_test_plan.files_by_shard(plan(root))
    for shard in ci_test_plan.TEST_SHARDS:
        args = ["ci_test_plan.py", "--lane", shard.lane, "--shard", shard.name]
        monkeypatch.setattr(sys, "argv", args)
        assert ci_test_plan.main() == 0
        assert capsys.readouterr().out.splitlines() == files[shard.name]


@pytest.mark.parametrize("layout", ["private", "public"])
def test_evidence_list_requires_every_shard_exactly_once(
    monkeypatch: pytest.MonkeyPatch, layout: str
) -> None:
    names = [s.name for s in ci_test_plan.shards_for_layout(layout)]
    command = ["ci_test_plan.py", "--layout", layout, "--check-shards"]
    monkeypatch.setattr(sys, "argv", [*command, *reversed(names)])
    assert ci_test_plan.main() == 0
    for invalid in [names[1:], [*names, names[0]], [*names[1:], "unknown"]]:
        monkeypatch.setattr(sys, "argv", [*command, *invalid])
        with pytest.raises(SystemExit):
            ci_test_plan.main()


def test_case_shards_are_stable_disjoint_and_exhaustive() -> None:
    nodeids = [f"tests/ui/test_main_window.py::test_case_{index}" for index in range(200)]

    partitions = [
        {nodeid for nodeid in nodeids if shard_for(nodeid, 3) == shard_index}
        for shard_index in range(3)
    ]

    assert set().union(*partitions) == set(nodeids)
    assert sum(len(partition) for partition in partitions) == len(nodeids)
    assert max(map(len, partitions)) - min(map(len, partitions)) < 30


def test_unmeasured_qt_cases_do_not_displace_measured_work() -> None:
    measured = {
        f"tests/ui/test_old.py::test_case_{i}": seconds
        for i, seconds in enumerate([10, 10, 10, 6, 5, 5, 5, 5, 4])
    }
    extra = [f"tests/ui/test_new.py::test_case_{i}" for i in range(9)]
    split = timing_balanced_shards([*measured, *extra], 4, measured)
    assert [sum(v for k, v in measured.items() if split[k] == i) for i in range(4)] == [15] * 4
    assert sorted(Counter(split[k] for k in extra).values()) == [2, 2, 2, 3]


def test_unmeasured_qt_cases_share_their_files_cost_across_shards() -> None:
    # Slow new window tests and cheap parametrized tests have the same estimate until measured.
    slow = [f"tests/ui/test_window.py::test_open_{i}" for i in range(24)]
    fast = [f"tests/ui/test_parser.py::test_split[{i}]" for i in range(80)]
    measured = {f"tests/ui/test_old.py::test_known_{i}": 1.0 for i in range(4)}
    cases = [*slow, *fast, *measured]
    split = timing_balanced_shards(cases, 4, measured)
    assert split == timing_balanced_shards(cases[::-1], 4, measured)
    assert Counter(split[node] for node in slow) == dict.fromkeys(range(4), 6)
    assert Counter(split[node] for node in fast) == dict.fromkeys(range(4), 20)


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
