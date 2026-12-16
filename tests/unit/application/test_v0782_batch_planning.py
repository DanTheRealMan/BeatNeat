"""0.7.82 part B (roadmap 28): the batch planner and the refusal memory (no media)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from beatneat.application.batch_planning import (
    MAX_REMEMBERED_REFUSALS,
    PlanItem,
    Refusal,
    RefusalMemory,
    components,
    plan_batches,
    plan_digest,
    split_batch,
)
from beatneat.db.engine import create_database, create_session_factory


def _items(*groups: tuple[str, int]) -> list[PlanItem]:
    """Items of components ``name`` with ``count`` members each."""

    return [
        PlanItem(key=f"{name}/{index:02d}", units=(f"unit:{name}",))
        for name, count in groups
        for index in range(count)
    ]


def test_components_join_items_sharing_any_unit() -> None:
    items = [
        PlanItem("a", ("album:1",)),
        PlanItem("b", ("album:1", "fingerprint:9")),
        PlanItem("c", ("fingerprint:9",)),
        PlanItem("d", ("album:2",)),
        PlanItem("E", ()),
    ]
    found = [[item.key for item in component] for component in components(items)]
    assert found == [["a", "b", "c"], ["d"], ["E"]]


def test_whole_components_are_packed_and_never_split() -> None:
    plan = plan_batches(
        _items(("A", 3), ("B", 3), ("C", 2), ("D", 5), ("E", 1)),
        max_weight=4,
        hard_max_weight=6,
    )
    assert [len(batch.items) for batch in plan.batches] == [3, 3, 2, 5, 1]
    plan = plan_batches(
        _items(("A", 1), ("B", 2), ("C", 1), ("D", 3)), max_weight=4, hard_max_weight=4
    )
    assert [len(batch.items) for batch in plan.batches] == [4, 3]
    for batch in plan.batches:
        names = {key.split("/")[0] for key in batch.items}
        for name in names:
            assert (
                sum(key.startswith(f"{name}/") for key in batch.items)
                == {
                    "A": 1,
                    "B": 2,
                    "C": 1,
                    "D": 3,
                }[name]
            )


def test_a_component_beyond_the_hard_maximum_is_refused_not_split() -> None:
    plan = plan_batches(_items(("A", 2), ("Big", 9)), max_weight=4, hard_max_weight=8)
    assert [len(batch.items) for batch in plan.batches] == [2]
    (oversized,) = plan.oversized
    assert oversized.weight == 9
    assert oversized.document()["code"] == "component_too_large"


def test_the_group_limit_is_a_second_dimension() -> None:
    items = [
        PlanItem(key=f"{name}/{index}", units=(f"u:{name}",), groups=1 if index == 0 else 0)
        for name in "ABCD"
        for index in range(2)
    ]
    plan = plan_batches(items, max_weight=100, hard_max_weight=100, max_groups=2, hard_max_groups=2)
    assert [batch.groups for batch in plan.batches] == [2, 2]
    halves = split_batch(plan.batches[0])
    assert halves is not None
    assert [len(half.items) for half in halves] == [2, 2]
    assert (
        split_batch(plan_batches(_items(("A", 2)), max_weight=4, hard_max_weight=4).batches[0])
        is None
    )


def test_the_plan_digest_is_stable() -> None:
    assert plan_digest({"b": [1, 2], "a": "x"}) == plan_digest({"a": "x", "b": [1, 2]})
    assert plan_digest({"a": 1}) != plan_digest({"a": 2})


@pytest.fixture
def memory(tmp_path: Path) -> RefusalMemory:
    engine = create_database(tmp_path / "refusals.sqlite3")
    return RefusalMemory(create_session_factory(engine))


def test_a_refusal_stands_while_its_state_is_unchanged(memory: RefusalMemory) -> None:
    memory.record("op", [Refusal("a", "write_refused", "1:1", "refused")])
    assert set(memory.standing("op", {"a": "1:1"}, max_age_days=30)) == {"a"}
    assert memory.standing("op", {"a": "1:2"}, max_age_days=30) == {}
    assert memory.standing("other", {"a": "1:1"}, max_age_days=30) == {}
    memory.record("op", [Refusal("a", "write_refused", "1:1", "refused")])
    (refusal,) = memory.standing("op", {"a": "1:1"}, max_age_days=30).values()
    assert refusal.count == 2 and refusal.document()["code"] == "write_refused"
    memory.record("op", cleared=["a"])
    assert memory.standing("op", {"a": "1:1"}, max_age_days=30) == {}
    assert memory.summary() == {}


def test_old_refusals_are_forgotten(memory: RefusalMemory) -> None:
    now = datetime(2026, 10, 24, tzinfo=UTC)
    early = RefusalMemory(memory._session_factory, now=lambda: now - timedelta(days=40))
    early.record("op", [Refusal("a", "x", "i")], max_age_days=365)
    current = RefusalMemory(memory._session_factory, now=lambda: now)
    assert current.standing("op", {"a": "i"}, max_age_days=30) == {}
    assert set(current.standing("op", {"a": "i"}, max_age_days=60)) == {"a"}
    current.record("op", [Refusal("b", "y", "j")], max_age_days=30)
    assert current.summary() == {"op": {"y": 1}}
    assert MAX_REMEMBERED_REFUSALS >= 10_000
