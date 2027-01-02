"""The research and write lanes (0.7.78, ``automation/lanes.py``): classification and scopes."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.lanes import (
    RESEARCH_OPERATIONS,
    UNBOUNDED,
    LaneEntry,
    LanePolicy,
    LaneScope,
    LaneUnavailableError,
    lane_of,
    scope_of,
)
from beatneat.automation.service import _capability_effects


def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def test_every_catalog_operation_has_the_lane_its_effect_gives() -> None:
    effects = _capability_effects()
    assert set(effects) >= RESEARCH_OPERATIONS
    lanes = {name: lane_of(name, effect) for name, effect in effects.items()}
    assert {name for name, lane in lanes.items() if lane == "research"} == RESEARCH_OPERATIONS
    writes = {name for name, lane in lanes.items() if lane == "write"}
    assert "library.full_auto.execute" in writes and "review.apply.execute" in writes
    assert "library.duplicates.remove.execute" in writes
    # Reads, previews, settings, the Plex-only sync and the run calls themselves are in no lane.
    for name in (
        "library.inventory.list",
        "library.full_auto.preview",
        "settings.update",
        "plex.sync.execute",
        "operations.runs.submit",
        "operations.runs.resume",
        "system.drain",
    ):
        assert lanes[name] is None, name
    # A takeover and its Undo change the paths a media writer would use.
    media_writes = {"writes media", "writes media and database"}
    assert {name for name in writes if effects[name] not in media_writes} == {
        "library.moved_folder.takeover.execute",
        "library.moved_folder.undo.execute",
    }


@pytest.mark.parametrize(
    ("operation", "arguments", "paths", "roots"),
    [
        ("library.process", {"paths": ["C:/a.mp3", "C:/b.mp3"]}, ["C:/a.mp3", "C:/b.mp3"], []),
        ("review.apply.execute", {"path": "C:/a.mp3", "candidate_id": "x"}, ["C:/a.mp3"], []),
        (
            "review.apply.bulk_execute",
            {"selections": [{"path": "C:/a.mp3"}, {"path": "C:/b.mp3"}], "confirmation_id": "c"},
            ["C:/a.mp3", "C:/b.mp3"],
            [],
        ),
        (
            "audio.trim.execute",
            {"requests": [{"path": "C:/a.mp3"}, {"path": "C:/b.mp3"}], "confirmation_id": "c"},
            ["C:/a.mp3", "C:/b.mp3"],
            [],
        ),
        (
            "library.delete.execute",
            {"paths": ["C:/a.mp3"], "successor_paths": {"C:/a.mp3": "C:/keep.mp3"}},
            ["C:/a.mp3", "C:/keep.mp3"],
            [],
        ),
        ("library.folder_art.quarantine.execute", {"folders": ["C:/Album"]}, [], ["C:/Album"]),
        (
            "artwork.embed.execute",
            {"path": "C:/a.mp3", "scope": "exact"},
            ["C:/a.mp3"],
            [],
        ),
    ],
)
def test_the_scope_names_the_files_of_the_arguments(
    operation: str, arguments: dict[str, object], paths: list[str], roots: list[str]
) -> None:
    scope = scope_of(operation, arguments)
    assert scope.paths == frozenset(_key(path) for path in paths)
    assert scope.roots == frozenset(_key(root) for root in roots)


@pytest.mark.parametrize(
    ("operation", "arguments"),
    [
        ("review.undo", {"operation_id": "op"}),
        ("duplicates.auto_deduplicate.execute", {"confirmation_id": "c", "limit": 10}),
        ("library.provider_retries.run_due", {"limit": 256}),
        ("artwork.embed.execute", {"path": "C:/a.mp3"}),  # the album cohort
        ("library.process", None),
    ],
)
def test_an_operation_whose_files_are_not_named_overlaps_everything(
    operation: str, arguments: dict[str, object] | None
) -> None:
    scope = scope_of(operation, arguments)
    assert scope.unbounded and scope.size is None
    assert scope.overlap(LaneScope(paths=frozenset({_key("C:/z.mp3")}))) >= 1


def test_overlaps_count_exact_paths_and_folders() -> None:
    a = LaneScope(paths=frozenset({_key("C:/Music/A/1.mp3"), _key("C:/Music/B/2.mp3")}))
    assert a.overlap(LaneScope(paths=frozenset({_key("C:/Music/C/3.mp3")}))) == 0
    assert a.overlap(LaneScope(paths=frozenset({_key("c:/music/a/1.mp3")}))) == (
        1 if os.name == "nt" else 0
    )
    folder = LaneScope(paths=frozenset(), roots=frozenset({_key("C:/Music/A")}))
    assert a.overlap(folder) == 1 and folder.overlap(a) == 1
    sibling = LaneScope(paths=frozenset(), roots=frozenset({_key("C:/Music/AB")}))
    assert a.overlap(sibling) == 0  # a folder name prefix is not its folder
    nested = LaneScope(paths=frozenset(), roots=frozenset({_key("C:/Music")}))
    assert folder.overlap(nested) == 1
    assert UNBOUNDED.overlap(UNBOUNDED) == 1


def test_the_policy_admits_disjoint_lanes_and_refuses_shared_files() -> None:
    policy = LanePolicy()
    write = LaneEntry("w", "library.full_auto.execute", "write", scope_of("x", {"paths": ["C:/a"]}))
    research = LaneEntry("r", "library.process", "research", scope_of("x", {"paths": ["C:/b"]}))
    policy.admit(research, [write])
    same = LaneEntry("s", "library.process", "research", scope_of("x", {"paths": ["C:/a"]}))
    with pytest.raises(LaneUnavailableError) as refused:
        policy.admit(same, [write])
    document = refused.value.document()
    assert document["error"] == "lane_conflict" and document["retry_after_seconds"] == 30
    assert document["conflicts"] == [
        {
            "operation": "library.full_auto.execute",
            "activity_id": "w",
            "run_id": None,
            "lane": "write",
            "shared_paths": 1,
        }
    ]
    # Same lane, or no lane: never held back.
    policy.admit(LaneEntry("r2", "library.deep_research", "research", UNBOUNDED), [research])
    policy.admit(LaneEntry("n", "settings.update", None, None), [write])
    policy.set_concurrent(False)
    with pytest.raises(LaneUnavailableError, match="Research beside writes is off") as refused:
        policy.admit(research, [write])
    assert refused.value.code == "lane_busy"


def test_the_setting_is_cached_and_refreshed_outside_the_lock() -> None:
    reads: list[int] = []
    value = {"on": False}
    now = {"t": 0.0}

    def load() -> bool:
        reads.append(1)
        return value["on"]

    policy = LanePolicy(load=load, clock=lambda: now["t"], refresh_seconds=30)
    assert policy.concurrent is True  # until it was read once
    assert policy.refresh() is False and len(reads) == 1
    value["on"] = True
    now["t"] = 10.0
    assert policy.refresh() is False and len(reads) == 1  # cached
    now["t"] = 31.0
    assert policy.refresh() is True and len(reads) == 2

    def broken() -> bool:
        raise RuntimeError("database unavailable")

    kept = LanePolicy(load=broken, concurrent=False)
    assert kept.refresh(force=True) is False


def test_the_registry_reports_both_lanes(tmp_path: Path) -> None:
    registry = ActivityRegistry(effects=_capability_effects(), lanes=LanePolicy())
    write = registry.begin(
        "library.full_auto.execute",
        transport="http",
        arguments={"paths": ["C:/a.mp3"], "confirmation_id": "c"},
    )
    research = registry.begin(
        "library.deep_research", transport="mcp", arguments={"paths": ["C:/b.mp3"]}
    )
    snapshot = registry.snapshot()
    assert snapshot["writing"] is True and snapshot["in_flight"] == 2
    assert snapshot["lanes"]["concurrent_now"] is True
    assert snapshot["lanes"]["write"]["operations"] == [write]
    assert snapshot["lanes"]["research"]["operations"] == [research]
    lanes = {item["operation"]: item["lane"] for item in snapshot["operations"]}
    assert lanes == {"library.full_auto.execute": "write", "library.deep_research": "research"}
    assert all(item["scope_paths"] == 1 for item in snapshot["operations"])
    registry.end(write)
    registry.end(research)
    assert registry.snapshot()["lanes"]["concurrent_now"] is False
    # Without a policy (a test double, the desktop) nothing is laned, as before 0.7.78.
    plain = ActivityRegistry(effects=_capability_effects())
    assert plain.snapshot()["lanes"] is None
    plain.end(plain.begin("library.process", transport="cli", arguments={"paths": ["C:/a"]}))
